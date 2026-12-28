from decimal import Decimal
import json
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.documents.services import ingest_uploaded_file
from apps.orders.models import Order
from apps.orders.services import create_customer_order
from apps.payments.models import Payment
from apps.payments.services import (
    PaymentVerificationError,
    TEST_SIMULATOR_SECRET,
    compute_razorpay_signature,
    process_razorpay_webhook,
    staff_confirm_offline_payment,
    verify_upi_gateway_callback,
)


@pytest.mark.django_db
def test_order_creation_ignores_client_totals_and_freezes_snapshot(client, shop_factory, make_pdf_bytes):
    _, shop = shop_factory()

    # Upload 4-page PDF via customer session
    up = client.post(
        reverse("documents:api_upload", kwargs={"shop_slug": shop.slug}),
        {"file": SimpleUploadedFile("doc.pdf", make_pdf_bytes(4), content_type="application/pdf")},
    )
    doc_id = up.json()["document"]["id"]

    # Attempt order submission even if a tampered total were injected; server computes exact A4 BW 4p = 4 * 2.00 = 8.00
    resp = client.post(
        reverse("orders:api_submit_order", kwargs={"shop_slug": shop.slug}),
        data=json.dumps({
            "customer_name": "Rohan",
            "customer_phone": "+919876543210",
            "payment_method": "cash",
            "grand_total": "0.01",  # Tampered field ignored!
            "idempotency_key": "idem-unique-1",
            "items": [{
                "document_id": doc_id,
                "paper_size": "A4",
                "color_mode": "bw",
                "duplex_mode": "single",
                "copies": 1,
            }],
        }),
        content_type="application/json",
    )
    assert resp.status_code == 201
    order = Order.objects.get(order_number=resp.json()["order_number"])
    assert order.grand_total == Decimal("8.00")
    assert order.payment_status == Order.PaymentStatus.UNPAID

    # Shop changes A4 BW rate to 5.00; existing order snapshot remains 8.00
    rule = shop.pricing_rules.get(paper_size="A4", paper_type="standard", color_mode="bw")
    rule.single_side_price = Decimal("5.00")
    rule.save()
    order.refresh_from_db()
    assert order.grand_total == Decimal("8.00")
    assert order.price_snapshot["grand_total"] == "8.00"

    # Duplicate idempotency_key returns same order without creating a second order
    resp2 = client.post(
        reverse("orders:api_submit_order", kwargs={"shop_slug": shop.slug}),
        data=json.dumps({
            "customer_name": "Rohan",
            "payment_method": "cash",
            "idempotency_key": "idem-unique-1",
            "items": [{"document_id": doc_id, "paper_size": "A4", "color_mode": "bw", "copies": 1}],
        }),
        content_type="application/json",
    )
    assert resp2.status_code == 201
    assert resp2.json()["order_number"] == order.order_number
    assert Order.objects.filter(shop=shop).count() == 1


@pytest.mark.django_db
def test_upi_gateway_signature_webhook_and_cash_rules(client, shop_factory, make_pdf_bytes):
    owner, shop = shop_factory()
    shop.settings.auto_print_on_paid_upi = True
    shop.settings.save()

    pdf = SimpleUploadedFile("bill.pdf", make_pdf_bytes(3), content_type="application/pdf")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="s1", uploaded_file=pdf)
    order = create_customer_order(
        shop=shop,
        customer_session_token="s1",
        customer_name="Priya",
        payment_method=Order.PaymentMethod.UPI_GATEWAY,
        item_configs=[{"document_id": str(doc.id), "paper_size": "A4", "color_mode": "color", "copies": 1}],
    )

    # Initiate test-mode UPI order
    init_resp = client.post(
        reverse("payments:api_upi_initiate", kwargs={"order_number": order.order_number}) + f"?token={order.tracking_token}"
    )
    assert init_resp.status_code == 200
    gw_order_id = init_resp.json()["gateway_order_id"]

    # Forged signature must fail
    with pytest.raises(PaymentVerificationError):
        verify_upi_gateway_callback(
            order=order,
            gateway_order_id=gw_order_id,
            gateway_payment_id="pay_fake_123",
            gateway_signature="forged_sig",
        )

    # Valid signed Razorpay webhook marks paid & auto-queues print job
    wh_body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_wh_001", "order_id": gw_order_id}}},
    }).encode("utf-8")
    import hmac, hashlib
    wh_sig = hmac.new(TEST_SIMULATOR_SECRET.encode("utf-8"), wh_body, hashlib.sha256).hexdigest()

    wh_resp = client.post(
        reverse("payments:razorpay_webhook"),
        data=wh_body,
        content_type="application/json",
        HTTP_X_RAZORPAY_SIGNATURE=wh_sig,
    )
    assert wh_resp.status_code == 200
    order.refresh_from_db()
    assert order.payment_status == Order.PaymentStatus.PAID
    assert order.status == Order.Status.ACCEPTED
    assert order.print_jobs.count() == 1

    # Duplicate webhook delivery does not double-process or fail
    wh_resp2 = client.post(
        reverse("payments:razorpay_webhook"),
        data=wh_body,
        content_type="application/json",
        HTTP_X_RAZORPAY_SIGNATURE=wh_sig,
    )
    assert wh_resp2.status_code == 200
    assert order.print_jobs.count() == 1


@pytest.mark.django_db
def test_cash_remains_unpaid_until_staff_confirms(shop_factory, make_pdf_bytes):
    owner, shop = shop_factory()
    pdf = SimpleUploadedFile("cash.pdf", make_pdf_bytes(1), content_type="application/pdf")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="s2", uploaded_file=pdf)
    order = create_customer_order(
        shop=shop,
        customer_session_token="s2",
        customer_name="Amit",
        payment_method=Order.PaymentMethod.CASH,
        item_configs=[{"document_id": str(doc.id), "paper_size": "A4", "color_mode": "bw", "copies": 1}],
    )
    assert order.payment_status == Order.PaymentStatus.UNPAID
    staff_confirm_offline_payment(order, staff_user=owner)
    order.refresh_from_db()
    assert order.payment_status == Order.PaymentStatus.PAID
    assert order.payment.confirmed_by == owner

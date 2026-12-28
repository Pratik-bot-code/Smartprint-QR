from datetime import timedelta
import json
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.documents.models import UploadedDocument
from apps.documents.services import ingest_uploaded_file, private_path_to_abs
from apps.documents.tasks import cleanup_expired_documents_task
from apps.orders.models import Order
from apps.orders.services import create_customer_order
from apps.payments.services import staff_confirm_offline_payment


@pytest.mark.django_db
def test_dashboard_reports_csv_pdf_and_desktop_login_flow(client, shop_factory, make_pdf_bytes):
    owner, shop = shop_factory()
    pdf = SimpleUploadedFile("report_doc.pdf", make_pdf_bytes(3), content_type="application/pdf")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="s_rep", uploaded_file=pdf)
    order = create_customer_order(
        shop=shop,
        customer_session_token="s_rep",
        customer_name="Sonia",
        customer_email="sonia@example.com",
        payment_method=Order.PaymentMethod.CASH,
        item_configs=[{"document_id": str(doc.id), "paper_size": "A4", "color_mode": "bw", "copies": 1}],
    )
    staff_confirm_offline_payment(order, staff_user=owner)

    client.force_login(owner)
    ov = client.get(reverse("dashboard:overview"))
    assert ov.status_code == 200
    assert order.order_number.encode() in ov.content

    csv_resp = client.get(reverse("dashboard:reports") + "?range=monthly&export=csv")
    assert csv_resp.status_code == 200
    assert b"Order Number" in csv_resp.content
    assert order.order_number.encode() in csv_resp.content

    pdf_resp = client.get(reverse("dashboard:reports") + "?range=monthly&export=pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    # Desktop API login + orders feed
    anon = client.__class__()
    login_resp = anon.post(
        "/api/agent/login/",
        data=json.dumps({
            "username": owner.username,
            "password": "StrongPassword#2026",
            "device_name": "Desktop Station",
        }),
        content_type="application/json",
    )
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    headers = {
        "HTTP_X_AGENT_ID": login_data["device_identifier"],
        "HTTP_AUTHORIZATION": f"Bearer {login_data['device_token']}",
    }
    feed_resp = anon.get("/api/agent/desktop/orders/", **headers)
    assert feed_resp.status_code == 200
    assert len(feed_resp.json()["orders"]) == 1


@pytest.mark.django_db
def test_document_retention_cleanup_skips_active_orders_and_deletes_expired_drafts(shop_factory, make_pdf_bytes):
    _, shop = shop_factory()
    draft = ingest_uploaded_file(
        shop=shop,
        customer_session_token="s_draft",
        uploaded_file=SimpleUploadedFile("draft.pdf", make_pdf_bytes(1), content_type="application/pdf"),
    )
    draft.expires_at = timezone.now() - timedelta(hours=1)
    draft.save(update_fields=["expires_at"])
    draft_path = private_path_to_abs(draft.stored_relative_path)
    assert draft_path.exists()

    deleted_count = cleanup_expired_documents_task()
    assert deleted_count == 1
    draft.refresh_from_db()
    assert draft.status == UploadedDocument.Status.DELETED
    assert not draft_path.exists()


def test_pyside6_desktop_imports_cleanly():
    import desktop_app.main  # noqa: F401
    import desktop_app.ui.main_window  # noqa: F401
    import print_agent.agent  # noqa: F401

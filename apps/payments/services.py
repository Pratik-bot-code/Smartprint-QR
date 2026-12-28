from __future__ import annotations

from decimal import Decimal
import hashlib
import hmac
import json
import secrets

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
import requests

from apps.core.audit import record_audit
from apps.core.models import AuditLog
from apps.notifications.models import NotificationTemplate
from apps.notifications.services import dispatch_order_notification
from apps.orders.models import Order, OrderStatusHistory
from apps.payments.models import Payment, PaymentTransaction


class PaymentVerificationError(ValueError):
    """Raised when payment initiation, signature verification, or webhook validation fails."""


TEST_SIMULATOR_SECRET = "smartprint_qr_local_test_simulator_secret"


def is_razorpay_live_configured() -> bool:
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def _get_checkout_hmac_secret() -> str:
    if is_razorpay_live_configured():
        return settings.RAZORPAY_KEY_SECRET
    if settings.ALLOW_RAZORPAY_TEST_SIMULATOR:
        return TEST_SIMULATOR_SECRET
    raise PaymentVerificationError("UPI payment gateway credentials are not configured.")


def _get_webhook_hmac_secret() -> str:
    if settings.RAZORPAY_WEBHOOK_SECRET:
        return settings.RAZORPAY_WEBHOOK_SECRET
    if settings.ALLOW_RAZORPAY_TEST_SIMULATOR:
        return TEST_SIMULATOR_SECRET
    raise PaymentVerificationError("Razorpay webhook secret is not configured.")


@transaction.atomic
def initiate_upi_gateway_payment(order: Order) -> dict:
    """Create or reuse a Razorpay Order (or Test Mode Simulator order) for UPI checkout."""
    payment = order.payment
    if payment.status == Payment.Status.PAID:
        return {"already_paid": True, "gateway_order_id": payment.gateway_order_id}

    amount_paise = int((order.grand_total * 100).to_integral_value())
    if amount_paise < 100:
        raise PaymentVerificationError("Gateway UPI payment requires an amount of at least INR 1.00.")

    if is_razorpay_live_configured():
        resp = requests.post(
            "https://api.razorpay.com/v1/orders",
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            json={
                "amount": amount_paise,
                "currency": "INR",
                "receipt": order.order_number,
                "notes": {"shop_id": str(order.shop_id), "order_number": order.order_number},
            },
            timeout=10,
        )
        if not resp.ok:
            raise PaymentVerificationError(f"Razorpay order creation failed: {resp.text[:250]}")
        rzp_order = resp.json()
        gateway_order_id = rzp_order["id"]
        provider = "razorpay"
        key_id = settings.RAZORPAY_KEY_ID
        is_test_simulator = False
    elif settings.ALLOW_RAZORPAY_TEST_SIMULATOR:
        gateway_order_id = payment.gateway_order_id or f"order_test_{secrets.token_hex(8)}"
        rzp_order = {
            "id": gateway_order_id,
            "amount": amount_paise,
            "currency": "INR",
            "receipt": order.order_number,
            "status": "created",
            "mode": "test_simulator",
        }
        provider = "razorpay_test_simulator"
        key_id = "rzp_test_simulator"
        is_test_simulator = True
    else:
        raise PaymentVerificationError("UPI gateway is not configured for this environment.")

    payment.provider = provider
    payment.status = Payment.Status.PENDING
    payment.gateway_order_id = gateway_order_id
    payment.raw_gateway_payload = rzp_order
    payment.save(update_fields=["provider", "status", "gateway_order_id", "raw_gateway_payload", "updated_at"])

    PaymentTransaction.objects.create(
        payment=payment,
        event_type="gateway_order_created",
        external_event_id=f"create:{gateway_order_id}",
        amount=order.grand_total,
        status="created",
        payload=rzp_order,
    )

    return {
        "already_paid": False,
        "provider": provider,
        "is_test_simulator": is_test_simulator,
        "key_id": key_id,
        "gateway_order_id": gateway_order_id,
        "amount_paise": amount_paise,
        "currency": "INR",
        "order_number": order.order_number,
    }


def compute_razorpay_signature(gateway_order_id: str, gateway_payment_id: str, secret: str) -> str:
    payload = f"{gateway_order_id}|{gateway_payment_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


@transaction.atomic
def _finalize_verified_paid(payment: Payment, *, event_type: str, external_event_id: str, payload: dict) -> Payment:
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    now = timezone.now()
    if payment.status == Payment.Status.PAID:
        return payment

    payment.status = Payment.Status.PAID
    payment.paid_at = now
    payment.save(update_fields=["status", "paid_at", "updated_at"])

    order.payment_status = Order.PaymentStatus.PAID
    order.save(update_fields=["payment_status", "updated_at"])

    try:
        PaymentTransaction.objects.create(
            payment=payment,
            event_type=event_type,
            external_event_id=external_event_id,
            amount=payment.amount,
            status="paid",
            payload=payload,
        )
    except IntegrityError:
        # Duplicate transaction event safely ignored
        return payment

    dispatch_order_notification(order, NotificationTemplate.EventKey.PAYMENT_CONFIRMED)

    # Auto-accept & auto-queue ONLY if shop explicitly configured auto_print_on_paid_upi
    shop_settings = getattr(order.shop, "settings", None)
    if shop_settings and shop_settings.auto_print_on_paid_upi and order.status == Order.Status.PENDING:
        order.status = Order.Status.ACCEPTED
        order.accepted_at = now
        order.save(update_fields=["status", "accepted_at", "updated_at"])
        OrderStatusHistory.objects.create(
            order=order,
            from_status=Order.Status.PENDING,
            to_status=Order.Status.ACCEPTED,
            note="Auto-accepted after verified UPI payment",
        )
        from apps.printing.models import PrintJob
        from apps.printing.services import queue_print_jobs_for_order

        queue_print_jobs_for_order(
            order,
            trigger_mode=PrintJob.TriggerMode.AUTO,
            actor_label="system:auto_print_upi",
        )
    return payment


@transaction.atomic
def verify_upi_gateway_callback(
    *,
    order: Order,
    gateway_order_id: str,
    gateway_payment_id: str,
    gateway_signature: str,
    request=None,
) -> Payment:
    """Server-side HMAC-SHA256 verification of Razorpay UPI checkout callback."""
    payment = Payment.objects.select_for_update().get(order=order)
    if payment.status == Payment.Status.PAID and payment.gateway_payment_id == gateway_payment_id:
        return payment

    if not payment.gateway_order_id or payment.gateway_order_id != gateway_order_id:
        raise PaymentVerificationError("Gateway order ID mismatch.")

    secret = _get_checkout_hmac_secret()
    expected = compute_razorpay_signature(gateway_order_id, gateway_payment_id, secret)
    if not hmac.compare_digest(expected, gateway_signature or ""):
        PaymentTransaction.objects.create(
            payment=payment,
            event_type="gateway_signature_failed",
            amount=payment.amount,
            status="failed",
            payload={"gateway_order_id": gateway_order_id, "gateway_payment_id": gateway_payment_id},
        )
        raise PaymentVerificationError("Invalid payment signature. Verification rejected.")

    payment.gateway_payment_id = gateway_payment_id
    payment.gateway_signature = gateway_signature
    payment.save(update_fields=["gateway_payment_id", "gateway_signature", "updated_at"])

    record_audit(
        action="payment.upi_verified",
        shop=order.shop,
        actor_type=AuditLog.ActorType.CUSTOMER,
        target_type="Payment",
        target_id=payment.id,
        request=request,
        metadata={"gateway_order_id": gateway_order_id, "gateway_payment_id": gateway_payment_id},
    )
    return _finalize_verified_paid(
        payment,
        event_type="gateway_verified",
        external_event_id=f"pay:{gateway_payment_id}",
        payload={"gateway_order_id": gateway_order_id, "gateway_payment_id": gateway_payment_id},
    )


@transaction.atomic
def process_razorpay_webhook(*, raw_body: bytes, signature_header: str, request=None) -> str:
    """Verify X-Razorpay-Signature and process payment.captured / payment.failed idempotently."""
    secret = _get_webhook_hmac_secret()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not signature_header or not hmac.compare_digest(expected, signature_header):
        raise PaymentVerificationError("Invalid Razorpay webhook signature.")

    data = json.loads(raw_body.decode("utf-8"))
    event = data.get("event", "")
    pay_entity = ((data.get("payload") or {}).get("payment") or {}).get("entity") or {}
    gateway_order_id = pay_entity.get("order_id", "")
    gateway_payment_id = pay_entity.get("id", "")

    payment = Payment.objects.select_for_update().filter(gateway_order_id=gateway_order_id).first()
    if payment is None:
        return "ignored_unknown_order"

    if event == "payment.captured":
        if gateway_payment_id and not payment.gateway_payment_id:
            payment.gateway_payment_id = gateway_payment_id
            payment.save(update_fields=["gateway_payment_id", "updated_at"])
        _finalize_verified_paid(
            payment,
            event_type="webhook_captured",
            external_event_id=f"wh_cap:{gateway_payment_id or gateway_order_id}",
            payload=data,
        )
        record_audit(
            action="payment.webhook_captured",
            shop=payment.shop,
            actor_type=AuditLog.ActorType.WEBHOOK,
            target_type="Payment",
            target_id=payment.id,
            request=request,
        )
        return "processed_captured"

    if event == "payment.failed":
        if payment.status != Payment.Status.PAID:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            order = payment.order
            order.payment_status = Order.PaymentStatus.FAILED
            order.save(update_fields=["payment_status", "updated_at"])
            PaymentTransaction.objects.get_or_create(
                payment=payment,
                external_event_id=f"wh_fail:{gateway_payment_id or gateway_order_id}",
                defaults={
                    "event_type": "webhook_failed",
                    "amount": payment.amount,
                    "status": "failed",
                    "payload": data,
                },
            )
        return "processed_failed"

    return f"ignored_{event}"


@transaction.atomic
def submit_manual_upi_reference(order: Order, ut_reference: str) -> Payment:
    """
    Record customer-submitted UTR for a Static Shop UPI QR.
    Strictly keeps status as PENDING_VERIFICATION until staff confirms receipt!
    """
    payment = Payment.objects.select_for_update().get(order=order)
    if payment.method != Payment.Method.STATIC_UPI_QR:
        raise PaymentVerificationError("Order does not use manual shop UPI QR.")
    if payment.status == Payment.Status.PAID:
        return payment

    cleaned = (ut_reference or "").strip()[:100]
    if len(cleaned) < 6:
        raise PaymentVerificationError("Please enter a valid UPI transaction reference / UTR (min 6 chars).")

    payment.manual_upi_reference = cleaned
    payment.status = Payment.Status.PENDING_VERIFICATION
    payment.save(update_fields=["manual_upi_reference", "status", "updated_at"])

    order.payment_status = Order.PaymentStatus.PENDING_VERIFICATION
    order.save(update_fields=["payment_status", "updated_at"])

    PaymentTransaction.objects.create(
        payment=payment,
        event_type="manual_upi_submitted",
        amount=payment.amount,
        status="pending_verification",
        payload={"utr": cleaned},
    )
    return payment


@transaction.atomic
def staff_confirm_offline_payment(order: Order, *, staff_user, note: str = "", request=None) -> Payment:
    """Authorized shop staff confirms Cash at Counter or Manual Static UPI QR receipt."""
    payment = Payment.objects.select_for_update().get(order=order)
    if payment.status == Payment.Status.PAID:
        return payment

    payment.confirmed_by = staff_user
    payment.status = Payment.Status.PAID
    payment.paid_at = timezone.now()
    payment.save(update_fields=["confirmed_by", "status", "paid_at", "updated_at"])

    order.payment_status = Order.PaymentStatus.PAID
    order.save(update_fields=["payment_status", "updated_at"])

    event_name = "cash_confirmed" if payment.method == Payment.Method.CASH else "staff_upi_confirmed"
    PaymentTransaction.objects.create(
        payment=payment,
        event_type=event_name,
        amount=payment.amount,
        status="paid",
        payload={"confirmed_by": staff_user.username, "note": note},
    )
    record_audit(
        action=f"payment.{event_name}",
        shop=order.shop,
        actor=staff_user,
        target_type="Payment",
        target_id=payment.id,
        request=request,
        metadata={"order_number": order.order_number, "amount": str(payment.amount)},
    )
    dispatch_order_notification(order, NotificationTemplate.EventKey.PAYMENT_CONFIRMED)
    return payment


@transaction.atomic
def staff_mark_refunded(order: Order, *, staff_user, amount: Decimal | None = None, note: str = "", request=None) -> Payment:
    """Record a refund for a paid order (issues Razorpay refund API if live gateway is configured)."""
    payment = Payment.objects.select_for_update().get(order=order)
    if payment.status != Payment.Status.PAID:
        raise PaymentVerificationError("Only verified paid orders can be refunded.")

    refund_amt = amount if amount is not None else payment.amount
    if refund_amt <= 0 or refund_amt > payment.amount:
        raise PaymentVerificationError("Invalid refund amount.")

    if payment.provider == "razorpay" and payment.gateway_payment_id and is_razorpay_live_configured():
        resp = requests.post(
            f"https://api.razorpay.com/v1/payments/{payment.gateway_payment_id}/refund",
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            json={"amount": int((refund_amt * 100).to_integral_value())},
            timeout=10,
        )
        if not resp.ok:
            raise PaymentVerificationError(f"Gateway refund failed: {resp.text[:250]}")

    payment.status = Payment.Status.REFUNDED
    payment.refund_amount = refund_amt
    payment.refunded_at = timezone.now()
    payment.save(update_fields=["status", "refund_amount", "refunded_at", "updated_at"])

    order.payment_status = Order.PaymentStatus.REFUNDED
    order.save(update_fields=["payment_status", "updated_at"])

    PaymentTransaction.objects.create(
        payment=payment,
        event_type="refund_issued",
        amount=refund_amt,
        status="refunded",
        payload={"refunded_by": staff_user.username, "note": note},
    )
    record_audit(
        action="payment.refunded",
        shop=order.shop,
        actor=staff_user,
        target_type="Payment",
        target_id=payment.id,
        request=request,
        metadata={"order_number": order.order_number, "refund_amount": str(refund_amt)},
    )
    return payment

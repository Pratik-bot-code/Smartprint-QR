from __future__ import annotations

import json
import secrets
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.documents.views import get_or_create_customer_token
from apps.orders.models import Order
from apps.payments.services import (
    PaymentVerificationError,
    TEST_SIMULATOR_SECRET,
    compute_razorpay_signature,
    initiate_upi_gateway_payment,
    process_razorpay_webhook,
    submit_manual_upi_reference,
    verify_upi_gateway_callback,
)


def _get_customer_authorized_order(request, order_number: str) -> Order:
    order = get_object_or_404(Order.objects.select_related("shop", "payment"), order_number=order_number)
    token_param = request.GET.get("token") or request.headers.get("X-Order-Token") or ""
    session_tok = get_or_create_customer_token(request)
    if token_param == order.tracking_token or session_tok == order.customer_session_token:
        return order
    raise PermissionDenied("Invalid order tracking credentials.")


@require_POST
def initiate_upi_api(request, order_number: str):
    order = _get_customer_authorized_order(request, order_number)
    try:
        payload = initiate_upi_gateway_payment(order)
    except PaymentVerificationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(payload)


@require_POST
def verify_upi_api(request, order_number: str):
    order = _get_customer_authorized_order(request, order_number)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
        payment = verify_upi_gateway_callback(
            order=order,
            gateway_order_id=body.get("razorpay_order_id", ""),
            gateway_payment_id=body.get("razorpay_payment_id", ""),
            gateway_signature=body.get("razorpay_signature", ""),
            request=request,
        )
    except (json.JSONDecodeError, PaymentVerificationError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"status": payment.status, "order_status": order.status, "payment_status": order.payment_status})


@require_POST
def simulate_upi_test_api(request, order_number: str):
    """
    Test-mode simulator endpoint (active ONLY when ALLOW_RAZORPAY_TEST_SIMULATOR=True and no live keys).
    Generates a real HMAC-SHA256 signature and passes it through verify_upi_gateway_callback.
    """
    if not settings.ALLOW_RAZORPAY_TEST_SIMULATOR:
        return JsonResponse({"error": "Test mode simulator is disabled."}, status=403)
    order = _get_customer_authorized_order(request, order_number)
    try:
        init_data = initiate_upi_gateway_payment(order)
        if init_data.get("already_paid"):
            return JsonResponse({"status": "paid", "order_status": order.status})
        if not init_data.get("is_test_simulator"):
            return JsonResponse({"error": "Live Razorpay credentials are active; test simulator cannot be used."}, status=400)
        gw_order_id = init_data["gateway_order_id"]
        gw_pay_id = f"pay_test_{secrets.token_hex(8)}"
        sig = compute_razorpay_signature(gw_order_id, gw_pay_id, TEST_SIMULATOR_SECRET)
        payment = verify_upi_gateway_callback(
            order=order,
            gateway_order_id=gw_order_id,
            gateway_payment_id=gw_pay_id,
            gateway_signature=sig,
            request=request,
        )
    except PaymentVerificationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    order.refresh_from_db()
    return JsonResponse({"status": payment.status, "order_status": order.status, "payment_status": order.payment_status})


@require_POST
def submit_manual_upi_api(request, order_number: str):
    order = _get_customer_authorized_order(request, order_number)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
        payment = submit_manual_upi_reference(order, body.get("utr", ""))
    except (json.JSONDecodeError, PaymentVerificationError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "status": payment.status,
            "utr": payment.manual_upi_reference,
            "message": "Reference submitted. Shop staff will verify and confirm your UPI payment.",
        }
    )


@csrf_exempt
@require_POST
def razorpay_webhook_view(request):
    sig = request.META.get("HTTP_X_RAZORPAY_SIGNATURE", "")
    try:
        outcome = process_razorpay_webhook(raw_body=request.body, signature_header=sig, request=request)
    except PaymentVerificationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return HttpResponse(outcome, status=200)

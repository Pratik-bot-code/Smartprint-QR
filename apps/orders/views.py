from __future__ import annotations

import json
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.documents.models import UploadedDocument
from apps.documents.views import build_signed_doc_url, get_or_create_customer_token
from apps.orders.models import Order
from apps.orders.services import OrderCreationError, create_customer_order
from apps.payments.services import is_razorpay_live_configured
from apps.pricing.models import ExtraService, PaperSizeConfig, PricingRule, ShopPricingProfile
from apps.shops.models import Shop
from apps.shops.signals import public_shop_cache_key


def customer_shop_portal(request, slug: str):
    """Mobile-first public ordering page opened after scanning a shop's QR code."""
    cache_key = public_shop_cache_key(slug)
    cached = cache.get(cache_key)
    if cached is None:
        shop = get_object_or_404(
            Shop.objects.select_related("settings", "pricing_profile"),
            slug=slug,
            is_active=True,
        )
        paper_sizes = list(PaperSizeConfig.objects.filter(shop=shop, is_enabled=True).order_by("code"))
        rules = list(PricingRule.objects.filter(shop=shop, is_active=True))
        extras = list(ExtraService.objects.filter(shop=shop, is_active=True))
        pricing_profile = getattr(shop, "pricing_profile", None) or ShopPricingProfile.objects.get_or_create(shop=shop)[0]
        cached = {
            "shop": shop,
            "shop_settings": shop.settings,
            "paper_sizes": paper_sizes,
            "rules": rules,
            "extras": extras,
            "pricing_profile": pricing_profile,
        }
        cache.set(cache_key, cached, timeout=180)
    else:
        shop = cached["shop"]
        paper_sizes = cached["paper_sizes"]
        rules = cached["rules"]
        extras = cached["extras"]
        pricing_profile = cached["pricing_profile"]

    customer_token = get_or_create_customer_token(request)

    # Restore any unattached draft documents from this customer's session (never cached globally)
    draft_docs = UploadedDocument.objects.filter(
        shop=shop,
        customer_session_token=customer_token,
        status=UploadedDocument.Status.VALIDATED,
    ).order_by("created_at")

    draft_payload = [
        {
            "id": str(d.id),
            "original_filename": d.original_filename,
            "file_type": d.file_type,
            "file_size_bytes": d.file_size_bytes,
            "page_count": d.page_count,
            "image_width": d.image_width,
            "image_height": d.image_height,
            "rotation_degrees": d.rotation_degrees,
            "is_passport_or_photo_edit": d.is_passport_or_photo_edit,
            "preview_url": build_signed_doc_url(request, d, variant="preview"),
        }
        for d in draft_docs
    ]

    shop_settings = cached["shop_settings"]
    return render(
        request,
        "customer/shop_portal.html",
        {
            "shop": shop,
            "shop_settings": shop_settings,
            "paper_sizes": paper_sizes,
            "rules": rules,
            "extras": extras,
            "pricing_profile": pricing_profile,
            "draft_docs_json": json.dumps(draft_payload),
            "max_file_mb": shop_settings.max_upload_file_size_mb,
        },
    )


@require_POST
def submit_order_api(request, shop_slug: str):
    shop = get_object_or_404(Shop.objects.select_related("settings"), slug=shop_slug, is_active=True)
    customer_token = get_or_create_customer_token(request)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON request."}, status=400)

    try:
        order = create_customer_order(
            shop=shop,
            customer_session_token=customer_token,
            customer_name=body.get("customer_name", ""),
            customer_phone=body.get("customer_phone", ""),
            customer_email=body.get("customer_email", ""),
            customer_notes=body.get("customer_notes", ""),
            payment_method=body.get("payment_method", Order.PaymentMethod.CASH),
            item_configs=body.get("items") or [],
            idempotency_key=body.get("idempotency_key") or None,
            request=request,
        )
    except OrderCreationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    track_url = (
        reverse("orders:track_order", kwargs={"order_number": order.order_number})
        + f"?token={order.tracking_token}"
    )
    return JsonResponse(
        {
            "order_number": order.order_number,
            "tracking_token": order.tracking_token,
            "tracking_url": track_url,
            "payment_method": order.payment_method,
            "grand_total": str(order.grand_total),
        },
        status=201,
    )


def _authorize_customer_order(request, order: Order) -> None:
    token = request.GET.get("token") or request.headers.get("X-Order-Token") or ""
    session_tok = request.session.get("smartprint_customer_token")
    if token == order.tracking_token or (session_tok and session_tok == order.customer_session_token):
        return
    raise PermissionDenied("Valid tracking link or session required to view this order.")


def customer_order_track(request, order_number: str):
    order = get_object_or_404(
        Order.objects.select_related("shop", "shop__settings", "payment").prefetch_related(
            "items__config", "status_history", "notifications"
        ),
        order_number=order_number,
    )
    _authorize_customer_order(request, order)

    # Build UPI deep link for static shop UPI QR if configured
    upi_uri = ""
    shop_settings = order.shop.settings
    if shop_settings.static_upi_id:
        payee = shop_settings.static_upi_payee_name or order.shop.name
        upi_uri = (
            f"upi://pay?pa={shop_settings.static_upi_id}&pn={payee}"
            f"&am={order.grand_total}&cu=INR&tn=Order+{order.order_number}"
        )

    return render(
        request,
        "customer/order_track.html",
        {
            "order": order,
            "shop": order.shop,
            "shop_settings": shop_settings,
            "payment": order.payment,
            "upi_uri": upi_uri,
            "is_live_razorpay": is_razorpay_live_configured(),
            "allow_test_simulator": settings.ALLOW_RAZORPAY_TEST_SIMULATOR,
        },
    )


@require_GET
def customer_order_track_api(request, order_number: str):
    order = get_object_or_404(Order.objects.select_related("payment"), order_number=order_number)
    _authorize_customer_order(request, order)
    return JsonResponse(
        {
            "order_number": order.order_number,
            "status": order.status,
            "status_display": order.get_status_display(),
            "payment_method": order.payment_method,
            "payment_status": order.payment_status,
            "payment_status_display": order.get_payment_status_display(),
            "grand_total": str(order.grand_total),
            "updated_at": order.updated_at.isoformat(),
        }
    )


def customer_order_lookup(request):
    """Order number + phone/token lookup page for returning customers."""
    error = None
    if request.method == "POST":
        order_number = (request.POST.get("order_number") or "").strip().upper()
        phone_or_token = (request.POST.get("verifier") or "").strip()
        order = Order.objects.filter(order_number=order_number).first()
        if order and (
            phone_or_token == order.tracking_token
            or (order.customer_phone and phone_or_token[-6:] == order.customer_phone[-6:] and len(phone_or_token) >= 6)
        ):
            return redirect(
                reverse("orders:track_order", kwargs={"order_number": order.order_number})
                + f"?token={order.tracking_token}"
            )
        error = "No matching order found with that Order Number and Phone/Token."
    return render(request, "customer/order_lookup.html", {"error": error})

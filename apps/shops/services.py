from __future__ import annotations

import io
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
import qrcode
from qrcode.constants import ERROR_CORRECT_H
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from apps.shops.models import (
    Shop,
    ShopQRCode,
    ShopSettings,
    ShopStaff,
    ShopSubscription,
    SubscriptionPlan,
)


def _is_local_url(url: str) -> bool:
    lowered = (url or "").lower()
    return any(h in lowered for h in ("127.0.0.1", "localhost", "testserver"))


def resolve_public_base_url(request=None, base_url: str | None = None) -> str:
    """Resolve the public deployment base URL, preferring production URLs over localhost."""
    configured = (settings.SITE_BASE_URL or "").rstrip("/")
    if base_url and not _is_local_url(base_url):
        return base_url.rstrip("/")
    if configured and not _is_local_url(configured):
        return configured
    if request is not None:
        host = request.get_host()
        req_url = f"{request.scheme}://{host}".rstrip("/")
        if not _is_local_url(req_url):
            return req_url
    return (base_url or configured or "http://127.0.0.1:8000").rstrip("/")


def build_shop_qr_url(shop: Shop, base_url: str | None = None) -> str:
    root = resolve_public_base_url(base_url=base_url)
    return f"{root}/q/{shop.public_token}/"


def ensure_qr_matches_public_url(shop: Shop, request=None) -> ShopQRCode:
    """Ensure the shop's QR code exists, has valid PNG/PDF files, and points to the live public URL."""
    desired_base = resolve_public_base_url(request=request)
    desired_url = build_shop_qr_url(shop, base_url=desired_base)
    qr_code = getattr(shop, "qr_code", None)
    needs_regen = (
        qr_code is None
        or not qr_code.qr_image
        or not qr_code.poster_pdf
        or not qr_code.qr_image.storage.exists(qr_code.qr_image.name)
        or not qr_code.poster_pdf.storage.exists(qr_code.poster_pdf.name)
        or (_is_local_url(qr_code.target_url) and not _is_local_url(desired_url))
    )
    if needs_regen:
        return generate_shop_qr_assets(shop, base_url=desired_base)
    return qr_code


def generate_shop_qr_assets(shop: Shop, base_url: str | None = None) -> ShopQRCode:
    """Generate branded QR code PNG and printable A4 counter standee PDF for a shop."""
    target_url = build_shop_qr_url(shop, base_url=base_url)

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_H,
        box_size=12,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F2744", back_color="#FFFFFF").convert("RGB")

    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()

    # Build printable A4 standee poster PDF
    pdf_buf = io.BytesIO()
    c = canvas.Canvas(pdf_buf, pagesize=A4)
    width, height = A4

    # Soft header banner
    c.setFillColor(colors.HexColor("#0F2744"))
    c.rect(0, height - 48 * mm, width, 48 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 24)
    c.drawCentredString(width / 2, height - 24 * mm, "SmartPrint QR")
    c.setFont("Helvetica", 12)
    c.drawCentredString(width / 2, height - 35 * mm, "Scan • Upload • Pay • Print in Seconds")

    # Shop title
    c.setFillColor(colors.HexColor("#0F2744"))
    c.setFont("Helvetica-Bold", 22)
    c.drawCentredString(width / 2, height - 68 * mm, shop.name[:48])

    if shop.full_address:
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 11)
        c.drawCentredString(width / 2, height - 77 * mm, shop.full_address[:80])

    # Card frame around QR
    card_w, card_h = 115 * mm, 115 * mm
    card_x = (width - card_w) / 2
    card_y = height - 205 * mm
    c.setStrokeColor(colors.HexColor("#2563EB"))
    c.setLineWidth(2)
    c.roundRect(card_x, card_y, card_w, card_h, 10 * mm, stroke=1, fill=0)

    qr_reader = ImageReader(io.BytesIO(png_bytes))
    qr_size = 98 * mm
    c.drawImage(
        qr_reader,
        (width - qr_size) / 2,
        card_y + (card_h - qr_size) / 2,
        width=qr_size,
        height=qr_size,
    )

    # Instructions
    c.setFillColor(colors.HexColor("#0F2744"))
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width / 2, card_y - 16 * mm, "How to Print Your Documents")
    c.setFillColor(colors.HexColor("#334155"))
    c.setFont("Helvetica", 11)
    steps = [
        "1. Open your phone camera or QR scanner and scan this code.",
        "2. Upload PDF, JPG or PNG files and choose copies, colour & paper size.",
        "3. Pay via UPI or choose Cash at Counter and track your order live.",
    ]
    for idx, line in enumerate(steps):
        c.drawCentredString(width / 2, card_y - (27 + idx * 8) * mm, line)

    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 9)
    c.drawCentredString(width / 2, 16 * mm, f"Direct Link: {target_url}")
    c.showPage()
    c.save()
    pdf_bytes = pdf_buf.getvalue()

    qr_record, _ = ShopQRCode.objects.get_or_create(
        shop=shop,
        defaults={"target_url": target_url},
    )
    qr_record.target_url = target_url
    qr_record.qr_image.save(f"qr_{shop.slug}.png", ContentFile(png_bytes), save=False)
    qr_record.poster_pdf.save(f"poster_{shop.slug}.pdf", ContentFile(pdf_bytes), save=False)
    qr_record.save()
    return qr_record


@transaction.atomic
def ensure_shop_defaults(shop: Shop, base_url: str | None = None) -> Shop:
    """Provision settings, owner staff membership, QR assets, trial plan, pricing, and templates."""
    ShopSettings.objects.get_or_create(shop=shop)
    ShopStaff.objects.get_or_create(
        shop=shop,
        user=shop.owner,
        defaults={"role": ShopStaff.StaffRole.OWNER},
    )
    generate_shop_qr_assets(shop, base_url=base_url)

    trial_plan, _ = SubscriptionPlan.objects.get_or_create(
        code="starter-trial",
        defaults={
            "name": "Starter Trial",
            "monthly_price_inr": 0,
            "max_monthly_orders": 1000,
            "max_printers": 5,
            "max_staff_accounts": 5,
            "is_default_trial": True,
            "features": {"auto_print": True, "photo_studio": True, "reports": True},
        },
    )
    ShopSubscription.objects.get_or_create(
        shop=shop,
        defaults={"plan": trial_plan, "status": ShopSubscription.Status.TRIALING},
    )

    # Lazy imports to avoid circular dependencies during initial app loading
    from apps.pricing.services import ensure_default_pricing_for_shop
    from apps.notifications.services import ensure_default_templates_for_shop

    ensure_default_pricing_for_shop(shop)
    ensure_default_templates_for_shop(shop)
    return shop

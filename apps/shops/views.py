from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.audit import record_audit
from apps.core.models import normalize_phone
from apps.shops.models import Shop, ShopQRCode, ShopStaff
from apps.shops.permissions import get_active_shop_and_membership, shop_staff_required
from apps.shops.services import ensure_shop_defaults, generate_shop_qr_assets

User = get_user_model()


def qr_entry_view(request, public_token: str):
    """Public endpoint encoded inside each shop's physical QR code."""
    shop = get_object_or_404(Shop, public_token=public_token, is_active=True)
    ShopQRCode.objects.filter(shop=shop).update(scan_count=F("scan_count") + 1)
    return redirect("orders:customer_shop_portal", slug=shop.slug)


@shop_staff_required()
def switch_active_shop_view(request, shop_id):
    membership = get_object_or_404(
        ShopStaff,
        user=request.user,
        shop_id=shop_id,
        is_active=True,
        shop__is_active=True,
    )
    request.session["active_shop_id"] = str(membership.shop_id)
    messages.success(request, f"Switched active shop to {membership.shop.name}.")
    return redirect("dashboard:overview")


@login_required
def register_additional_shop_view(request):
    """Allow a logged-in owner (or user without an active shop) to create a printing shop."""
    if request.method == "POST":
        name = (request.POST.get("shop_name") or "").strip()
        if not name:
            messages.error(request, "Shop name is required.")
            return redirect("shops:register_shop")
        shop = Shop.objects.create(
            owner=request.user,
            name=name,
            address_line1=(request.POST.get("address_line1") or "").strip(),
            city=(request.POST.get("city") or "").strip(),
            contact_phone=(request.POST.get("contact_phone") or "").strip(),
            contact_email=(request.POST.get("contact_email") or request.user.email).strip(),
        )
        ensure_shop_defaults(shop, base_url=f"{request.scheme}://{request.get_host()}")
        request.session["active_shop_id"] = str(shop.id)
        record_audit(action="shop.created_branch", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
        messages.success(request, f"Created new shop '{shop.name}'.")
        return redirect("dashboard:overview")
    return render(request, "dashboard/add_shop.html")


@shop_staff_required()
def qr_management_view(request):
    shop, _ = get_active_shop_and_membership(request)
    qr_code = getattr(shop, "qr_code", None)
    if qr_code is None or not qr_code.qr_image:
        qr_code = generate_shop_qr_assets(shop, base_url=f"{request.scheme}://{request.get_host()}")
    return render(request, "dashboard/qr_code.html", {"shop": shop, "qr_code": qr_code})


def _serve_qr_file(request, *, kind: str, download: bool) -> HttpResponse:
    shop, _ = get_active_shop_and_membership(request)
    qr_code = getattr(shop, "qr_code", None)
    field = qr_code.qr_image if (qr_code and kind == "png") else (qr_code.poster_pdf if qr_code else None)
    if qr_code is None or not field or not field.storage.exists(field.name):
        qr_code = generate_shop_qr_assets(shop, base_url=f"{request.scheme}://{request.get_host()}")
        field = qr_code.qr_image if kind == "png" else qr_code.poster_pdf

    with field.open("rb") as f:
        data = f.read()

    if kind == "png":
        resp = HttpResponse(data, content_type="image/png")
        filename = f"smartprint_qr_{shop.slug}.png"
    else:
        resp = HttpResponse(data, content_type="application/pdf")
        filename = f"smartprint_poster_{shop.slug}.pdf"

    disposition = "attachment" if download else "inline"
    resp["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    resp["Cache-Control"] = "private, no-cache"
    return resp


@shop_staff_required()
def qr_preview_png_view(request):
    return _serve_qr_file(request, kind="png", download=False)


@shop_staff_required()
def qr_download_png_view(request):
    return _serve_qr_file(request, kind="png", download=True)


@shop_staff_required()
def qr_download_pdf_view(request):
    return _serve_qr_file(request, kind="pdf", download=True)


@shop_staff_required()
@require_POST
def regenerate_qr_view(request):
    shop, membership = get_active_shop_and_membership(request)
    if membership.role not in {ShopStaff.StaffRole.OWNER, ShopStaff.StaffRole.MANAGER}:
        raise PermissionDenied("Only shop owners or managers can regenerate the shop QR code.")
    generate_shop_qr_assets(shop, base_url=f"{request.scheme}://{request.get_host()}")
    record_audit(action="shop.qr_regenerated", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
    messages.success(request, "Shop QR code and counter poster PDF regenerated.")
    return redirect("dashboard:qr_code")


@shop_staff_required("can_manage_staff")
def staff_management_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_manage_staff")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_staff":
            username = (request.POST.get("username") or "").strip()
            email = (request.POST.get("email") or "").strip().lower()
            phone = (request.POST.get("phone") or "").strip()
            norm_phone = normalize_phone(phone)
            password = request.POST.get("password") or ""
            role = request.POST.get("role") or ShopStaff.StaffRole.OPERATOR
            if not username or len(username) < 3 or not email or len(password) < 10:
                messages.error(request, "Username (3+ chars), valid email, and password (10+ chars) are required.")
            else:
                try:
                    User.username_validator(username)
                except ValidationError:
                    messages.error(request, "Username may only contain letters, numbers, and @/./+/-/_ (no spaces).")
                    return redirect("dashboard:staff")
                if User.objects.filter(username__iexact=username).exists() or User.objects.filter(email__iexact=email).exists():
                    messages.error(request, "User with that username or email already exists.")
                elif norm_phone and User.objects.filter(normalized_phone=norm_phone).exists():
                    messages.error(request, "User with that mobile number already exists.")
                else:
                    with transaction.atomic():
                        new_user = User.objects.create_user(
                            username=username,
                            email=email,
                            phone=phone,
                            password=password,
                            role=User.Role.SHOP_STAFF,
                        )
                        ShopStaff.objects.create(
                            shop=shop,
                            user=new_user,
                            role=role,
                            can_manage_orders=bool(request.POST.get("can_manage_orders")),
                            can_confirm_cash=bool(request.POST.get("can_confirm_cash")),
                            can_manage_pricing=bool(request.POST.get("can_manage_pricing")),
                            can_manage_printers=bool(request.POST.get("can_manage_printers")),
                            can_view_reports=bool(request.POST.get("can_view_reports")),
                        )
                        record_audit(
                            action="staff.added",
                            shop=shop,
                            actor=request.user,
                            target_type="User",
                            target_id=new_user.id,
                            request=request,
                            metadata={"username": username, "role": role},
                        )
                    messages.success(request, f"Added staff member '{username}'.")
        elif action == "toggle_staff":
            member_id = request.POST.get("member_id")
            member = get_object_or_404(ShopStaff, id=member_id, shop=shop)
            if member.role == ShopStaff.StaffRole.OWNER:
                messages.error(request, "Shop owner membership cannot be deactivated.")
            else:
                member.is_active = not member.is_active
                member.save(update_fields=["is_active", "updated_at"])
                record_audit(
                    action="staff.toggled",
                    shop=shop,
                    actor=request.user,
                    target_type="ShopStaff",
                    target_id=member.id,
                    request=request,
                    metadata={"is_active": member.is_active},
                )
                messages.success(request, f"Updated status for {member.user.username}.")
        return redirect("dashboard:staff")

    members = shop.staff_members.select_related("user").order_by("role", "user__username")
    return render(request, "dashboard/staff.html", {"shop": shop, "members": members})


@shop_staff_required()
def shop_settings_view(request):
    shop, membership = get_active_shop_and_membership(request)
    if membership.role not in {ShopStaff.StaffRole.OWNER, ShopStaff.StaffRole.MANAGER}:
        raise PermissionDenied("Only shop owners or managers can edit shop settings.")
    shop_settings = shop.settings
    if request.method == "POST":
        shop.name = (request.POST.get("name") or shop.name).strip()
        shop.tagline = (request.POST.get("tagline") or "").strip()
        shop.address_line1 = (request.POST.get("address_line1") or "").strip()
        shop.address_line2 = (request.POST.get("address_line2") or "").strip()
        shop.city = (request.POST.get("city") or "").strip()
        shop.state = (request.POST.get("state") or "").strip()
        shop.pincode = (request.POST.get("pincode") or "").strip()
        shop.contact_phone = (request.POST.get("contact_phone") or "").strip()
        shop.contact_email = (request.POST.get("contact_email") or "").strip()
        shop.gst_number = (request.POST.get("gst_number") or "").strip()
        shop.is_accepting_orders = bool(request.POST.get("is_accepting_orders"))
        if request.FILES.get("logo"):
            shop.logo = request.FILES["logo"]
        shop.save()

        shop_settings.allow_cash_payment = bool(request.POST.get("allow_cash_payment"))
        shop_settings.allow_upi_gateway = bool(request.POST.get("allow_upi_gateway"))
        shop_settings.allow_static_upi_qr = bool(request.POST.get("allow_static_upi_qr"))
        shop_settings.static_upi_id = (request.POST.get("static_upi_id") or "").strip()
        shop_settings.static_upi_payee_name = (request.POST.get("static_upi_payee_name") or "").strip()
        if request.FILES.get("static_upi_qr_image"):
            shop_settings.static_upi_qr_image = request.FILES["static_upi_qr_image"]
        shop_settings.auto_print_on_paid_upi = bool(request.POST.get("auto_print_on_paid_upi"))
        shop_settings.document_retention_hours = max(1, int(request.POST.get("document_retention_hours") or 24))
        shop_settings.max_upload_file_size_mb = max(1, min(100, int(request.POST.get("max_upload_file_size_mb") or 25)))
        shop_settings.notify_customer_email = bool(request.POST.get("notify_customer_email"))
        shop_settings.notify_customer_whatsapp = bool(request.POST.get("notify_customer_whatsapp"))
        shop_settings.save()

        record_audit(action="shop.settings_updated", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
        messages.success(request, "Shop settings saved successfully.")
        return redirect("dashboard:settings")

    return render(
        request,
        "dashboard/settings.html",
        {"shop": shop, "shop_settings": shop_settings, "subscription": getattr(shop, "subscription", None)},
    )

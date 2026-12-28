from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render

from apps.core.audit import record_audit
from apps.core.models import User
from apps.shops.models import Shop, ShopStaff
from apps.shops.services import ensure_shop_defaults


def landing_view(request):
    """SmartPrint QR SaaS public landing page."""
    demo_shop = Shop.objects.filter(is_active=True).select_related("qr_code").first()
    return render(
        request,
        "core/landing.html",
        {
            "demo_shop": demo_shop,
        },
    )


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:overview")
    if request.method == "POST":
        username_or_email = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username_or_email, password=password)
        if user is None and "@" in username_or_email:
            matched = User.objects.filter(email__iexact=username_or_email).first()
            if matched:
                user = authenticate(request, username=matched.username, password=password)
        if user is not None:
            login(request, user)
            record_audit(action="auth.login", actor=user, request=request)
            next_url = request.POST.get("next") or request.GET.get("next") or "dashboard:overview"
            return redirect(next_url)
        messages.error(request, "Invalid username/email or password.")
    return render(request, "accounts/login.html")


@login_required
def logout_view(request):
    if request.method == "POST":
        record_audit(action="auth.logout", actor=request.user, request=request)
        logout(request)
    return redirect("landing")


@transaction.atomic
def register_shop_owner_view(request):
    """Allow a new shop owner to create an account and register their first printing shop."""
    if request.user.is_authenticated and getattr(request, "active_shop", None):
        return redirect("dashboard:overview")

    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        email = (request.POST.get("email") or "").strip().lower()
        phone = (request.POST.get("phone") or "").strip()
        password = request.POST.get("password") or ""
        confirm_password = request.POST.get("confirm_password") or ""
        shop_name = (request.POST.get("shop_name") or "").strip()
        city = (request.POST.get("city") or "").strip()
        address_line1 = (request.POST.get("address_line1") or "").strip()

        errors = []
        if not username or len(username) < 3:
            errors.append("Username must be at least 3 characters.")
        if not email or "@" not in email:
            errors.append("Please enter a valid email address.")
        if len(password) < 10:
            errors.append("Password must be at least 10 characters for security.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if not shop_name:
            errors.append("Please enter your printing shop name.")
        if User.objects.filter(username__iexact=username).exists():
            errors.append("That username is already taken.")
        if User.objects.filter(email__iexact=email).exists():
            errors.append("An account with that email already exists.")

        if errors:
            for err in errors:
                messages.error(request, err)
            return render(request, "accounts/register.html", {"form_data": request.POST})

        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            phone=phone,
            role=User.Role.SHOP_OWNER,
        )
        shop = Shop.objects.create(
            owner=user,
            name=shop_name,
            address_line1=address_line1,
            city=city,
            contact_phone=phone,
            contact_email=email,
        )
        base_url = f"{request.scheme}://{request.get_host()}"
        ensure_shop_defaults(shop, base_url=base_url)

        login(request, user)
        request.session["active_shop_id"] = str(shop.id)
        record_audit(
            action="shop.registered",
            shop=shop,
            actor=user,
            target_type="Shop",
            target_id=shop.id,
            request=request,
        )
        messages.success(request, f"Welcome to SmartPrint QR! '{shop.name}' is ready.")
        return redirect("dashboard:overview")

    return render(request, "accounts/register.html", {"form_data": {}})

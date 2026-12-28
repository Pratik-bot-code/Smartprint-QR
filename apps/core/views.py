from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.audit import record_audit
from apps.core.models import User
from apps.shops.models import Shop
from apps.shops.services import ensure_shop_defaults


def _is_vercel_ephemeral_db() -> bool:
    return bool(getattr(settings, "IS_VERCEL", False) and not getattr(settings, "DATABASE_URL", ""))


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
        if getattr(request, "active_shop", None):
            return redirect("dashboard:overview")
        return redirect("shops:register_shop")

    entered_username = ""
    if request.method == "POST":
        entered_username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""

        user = authenticate(request, username=entered_username, password=password)
        if user is None and entered_username:
            # Support case-insensitive username or email sign-in
            if "@" in entered_username:
                matched = User.objects.filter(email__iexact=entered_username).first()
            else:
                matched = User.objects.filter(username__iexact=entered_username).first()
            if matched is not None:
                user = authenticate(request, username=matched.username, password=password)

        if user is not None:
            if not user.is_active:
                messages.error(request, "Your account is inactive. Please contact your shop owner.")
            else:
                login(request, user)
                record_audit(action="auth.login", actor=user, request=request)
                raw_next = (request.POST.get("next") or request.GET.get("next") or "").strip()
                if raw_next and url_has_allowed_host_and_scheme(
                    raw_next, allowed_hosts={request.get_host()}, require_https=request.is_secure()
                ):
                    return redirect(raw_next)
                if user.shop_memberships.filter(is_active=True, shop__is_active=True).exists():
                    return redirect("dashboard:overview")
                return redirect("shops:register_shop")
        else:
            messages.error(request, "Invalid username/email or password. Please check your spelling and try again.")

    return render(
        request,
        "accounts/login.html",
        {
            "entered_username": entered_username,
            "vercel_ephemeral_db": _is_vercel_ephemeral_db(),
        },
    )


@login_required
def logout_view(request):
    if request.method == "POST":
        record_audit(action="auth.logout", actor=request.user, request=request)
        logout(request)
    return redirect("landing")


@transaction.atomic
def register_shop_owner_view(request):
    """Allow a new shop owner to create an account and register their first printing shop."""
    if request.user.is_authenticated:
        if getattr(request, "active_shop", None):
            return redirect("dashboard:overview")
        return redirect("shops:register_shop")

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
        else:
            try:
                User.username_validator(username)
            except ValidationError:
                errors.append("Username may only contain letters, numbers, and @/./+/-/_ characters (no spaces).")

        if not email or "@" not in email or "." not in email.split("@")[-1]:
            errors.append("Please enter a valid email address.")
        if not shop_name:
            errors.append("Please enter your printing shop name.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if User.objects.filter(username__iexact=username).exists():
            errors.append("That username is already taken.")
        if User.objects.filter(email__iexact=email).exists():
            errors.append("An account with that email already exists.")

        if not errors:
            candidate = User(username=username, email=email, phone=phone, role=User.Role.SHOP_OWNER)
            try:
                validate_password(password, user=candidate)
            except ValidationError as exc:
                errors.extend(exc.messages)

        if errors:
            for err in errors:
                messages.error(request, err)
            return render(
                request,
                "accounts/register.html",
                {"form_data": request.POST, "vercel_ephemeral_db": _is_vercel_ephemeral_db()},
            )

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

    return render(
        request,
        "accounts/register.html",
        {"form_data": {}, "vercel_ephemeral_db": _is_vercel_ephemeral_db()},
    )

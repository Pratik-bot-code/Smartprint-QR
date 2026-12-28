from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.audit import record_audit
from apps.core.models import normalize_phone
from apps.shops.models import Shop
from apps.shops.services import ensure_shop_defaults, resolve_public_base_url

User = get_user_model()


def landing_view(request):
    """SmartPrint QR SaaS public landing page."""
    demo_shop = cache.get("smartprint:landing_demo_shop")
    if demo_shop is None:
        demo_shop = Shop.objects.filter(is_active=True).select_related("qr_code").first()
        cache.set("smartprint:landing_demo_shop", demo_shop, timeout=120)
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
        if request.user.role == User.Role.SHOP_STAFF:
            messages.warning(request, "No active shop assignment found for your staff account.")
            return redirect("landing")
        return redirect("shops:register_shop")

    entered_username = ""
    if request.method == "POST":
        entered_username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""

        user = authenticate(request, username=entered_username, password=password)
        if user is None and entered_username:
            # Check if the account exists but is inactive so we can show a clear status message
            lookup_q = (
                User.objects.filter(email__iexact=entered_username).first()
                if "@" in entered_username
                else User.objects.filter(username__iexact=entered_username).first()
            )
            if lookup_q is not None and not lookup_q.is_active and lookup_q.check_password(password):
                messages.error(request, "Your account is inactive. Please contact your shop owner.")
                return render(request, "accounts/login.html", {"entered_username": entered_username})

        if user is not None:
            if user.role == User.Role.SHOP_STAFF and not user.shop_memberships.filter(
                is_active=True, shop__is_active=True
            ).exists():
                messages.error(request, "Your staff access is currently inactive. Please contact your shop owner.")
            else:
                # Auto-heal owner membership if Shop exists without ShopStaff row
                if not user.shop_memberships.filter(is_active=True, shop__is_active=True).exists():
                    owned = Shop.objects.filter(owner=user, is_active=True).first()
                    if owned is not None:
                        from apps.shops.models import ShopStaff

                        ShopStaff.objects.update_or_create(
                            shop=owned,
                            user=user,
                            defaults={"role": ShopStaff.StaffRole.OWNER, "is_active": True},
                        )

                login(request, user)
                request.session.save()
                record_audit(action="auth.login", actor=user, request=request)
                raw_next = (request.POST.get("next") or request.GET.get("next") or "").strip()
                if (
                    raw_next
                    and not raw_next.startswith(("/accounts/login", "/accounts/register"))
                    and url_has_allowed_host_and_scheme(
                        raw_next, allowed_hosts={request.get_host()}, require_https=request.is_secure()
                    )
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
        },
    )


@login_required
def logout_view(request):
    if request.method == "POST":
        record_audit(action="auth.logout", actor=request.user, request=request)
        logout(request)
        request.session.flush()
    return redirect("landing")


def register_shop_owner_view(request):
    """Allow a new shop owner to create an account and register their first printing shop atomically."""
    if request.user.is_authenticated:
        if getattr(request, "active_shop", None):
            return redirect("dashboard:overview")
        return redirect("shops:register_shop")

    if request.method == "POST":
        full_name = (request.POST.get("full_name") or "").strip()
        username = (request.POST.get("username") or "").strip()
        email = (request.POST.get("email") or "").strip().lower()
        phone = (request.POST.get("phone") or "").strip()
        norm_phone = normalize_phone(phone)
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
        if not norm_phone or len(norm_phone) < 10:
            errors.append("Please enter a valid 10-digit mobile number.")
        if not shop_name:
            errors.append("Please enter your printing shop name.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if User.objects.filter(username__iexact=username).exists():
            errors.append("That username is already taken.")
        if User.objects.filter(email__iexact=email).exists():
            errors.append("An account with that email is already registered.")
        if norm_phone and User.objects.filter(normalized_phone=norm_phone).exists():
            errors.append("An account with that mobile number is already registered.")

        if not errors:
            candidate = User(username=username, email=email, phone=phone, role=User.Role.SHOP_OWNER)
            try:
                validate_password(password, user=candidate)
            except ValidationError as exc:
                errors.extend(exc.messages)

        if errors:
            for err in errors:
                messages.error(request, err)
            return render(request, "accounts/register.html", {"form_data": request.POST})

        name_parts = full_name.split(None, 1)
        first_name = name_parts[0][:150] if name_parts else ""
        last_name = name_parts[1][:150] if len(name_parts) > 1 else ""

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                    phone=phone,
                    first_name=first_name,
                    last_name=last_name,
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
                base_url = resolve_public_base_url(request=request)
                ensure_shop_defaults(shop, base_url=base_url)

                authed_user = authenticate(request, username=user.username, password=password)
                if authed_user is None:
                    raise RuntimeError("Automatic authentication failed after account creation.")
                login(request, authed_user)
                request.session["active_shop_id"] = str(shop.id)
                request.session.save()
                record_audit(
                    action="shop.registered",
                    shop=shop,
                    actor=authed_user,
                    target_type="Shop",
                    target_id=shop.id,
                    request=request,
                )
        except IntegrityError:
            messages.error(request, "An account with that username or email already exists.")
            return render(request, "accounts/register.html", {"form_data": request.POST})

        messages.success(request, f"Welcome to SmartPrint QR! '{shop.name}' is ready.")
        return redirect("dashboard:overview")

    return render(request, "accounts/register.html", {"form_data": {}})


@login_required
def profile_account_view(request):
    """Allow any authenticated owner/staff user to update profile details and password without logging out."""
    user = request.user
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_profile":
            first_name = (request.POST.get("first_name") or "").strip()[:150]
            last_name = (request.POST.get("last_name") or "").strip()[:150]
            email = (request.POST.get("email") or "").strip().lower()
            phone = (request.POST.get("phone") or "").strip()
            norm_phone = normalize_phone(phone)

            if not email or "@" not in email:
                messages.error(request, "Please enter a valid email address.")
            elif User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                messages.error(request, "Another account already uses that email address.")
            elif norm_phone and User.objects.filter(normalized_phone=norm_phone).exclude(pk=user.pk).exists():
                messages.error(request, "Another account already uses that phone number.")
            else:
                user.first_name = first_name
                user.last_name = last_name
                user.email = email
                user.phone = phone
                user.save()
                record_audit(
                    action="account.profile_updated",
                    shop=getattr(request, "active_shop", None),
                    actor=user,
                    target_type="User",
                    target_id=user.id,
                    request=request,
                )
                messages.success(request, "Account profile updated successfully.")
            return redirect("dashboard:profile")

        if action == "change_password":
            current_pw = request.POST.get("current_password") or ""
            new_pw = request.POST.get("new_password") or ""
            confirm_pw = request.POST.get("confirm_password") or ""
            if not user.check_password(current_pw):
                messages.error(request, "Current password is incorrect.")
            elif new_pw != confirm_pw:
                messages.error(request, "New passwords do not match.")
            else:
                try:
                    validate_password(new_pw, user=user)
                except ValidationError as exc:
                    for err in exc.messages:
                        messages.error(request, err)
                    return redirect("dashboard:profile")
                user.set_password(new_pw)
                user.save()
                update_session_auth_hash(request, user)
                request.session.save()
                record_audit(
                    action="account.password_changed",
                    shop=getattr(request, "active_shop", None),
                    actor=user,
                    target_type="User",
                    target_id=user.id,
                    request=request,
                )
                messages.success(request, "Password changed successfully. You remain logged in.")
            return redirect("dashboard:profile")

    return render(
        request,
        "dashboard/profile.html",
        {
            "profile_user": user,
            "active_shop": getattr(request, "active_shop", None),
        },
    )

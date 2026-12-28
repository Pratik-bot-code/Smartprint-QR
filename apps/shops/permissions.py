from __future__ import annotations

from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.shortcuts import redirect


def get_active_shop_and_membership(request: HttpRequest, required_perm: str | None = None):
    """Return (shop, membership) for the current authenticated user, enforcing isolation and permissions."""
    shop = getattr(request, "active_shop", None)
    membership = getattr(request, "shop_membership", None)
    if shop is None or membership is None:
        raise PermissionDenied("No active shop membership associated with your account.")
    if not membership.is_active or not shop.is_active:
        raise PermissionDenied("Shop membership is inactive.")
    if required_perm and not getattr(membership, required_perm, False):
        raise PermissionDenied(f"Missing required shop permission: {required_perm}")
    return shop, membership


def shop_staff_required(required_perm: str | None = None):
    """Decorator for dashboard views enforcing authentication, active shop membership, and permission."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request: HttpRequest, *args, **kwargs):
            shop = getattr(request, "active_shop", None)
            if shop is None:
                if getattr(request.user, "role", None) == "shop_staff":
                    raise PermissionDenied("Your staff membership is inactive or unassigned.")
                return redirect("shops:register_shop")
            get_active_shop_and_membership(request, required_perm=required_perm)
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator

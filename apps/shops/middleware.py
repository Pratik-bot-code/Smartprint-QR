from __future__ import annotations

from django.utils.deprecation import MiddlewareMixin

from apps.shops.models import ShopStaff


class ActiveShopMiddleware(MiddlewareMixin):
    """Attach the authenticated user's verified active shop and membership to request."""

    def process_request(self, request):
        request.active_shop = None
        request.shop_membership = None
        request.user_shops = []

        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return

        memberships = list(
            ShopStaff.objects.select_related("shop", "shop__settings")
            .filter(user=user, is_active=True, shop__is_active=True)
            .order_by("shop__name")
        )
        request.user_shops = [m.shop for m in memberships]
        if not memberships:
            return

        selected_id = request.session.get("active_shop_id")
        chosen = None
        if selected_id:
            for m in memberships:
                if str(m.shop_id) == str(selected_id):
                    chosen = m
                    break
        if chosen is None:
            chosen = memberships[0]
            request.session["active_shop_id"] = str(chosen.shop_id)

        request.active_shop = chosen.shop
        request.shop_membership = chosen

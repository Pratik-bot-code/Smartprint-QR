from __future__ import annotations

from django.utils.deprecation import MiddlewareMixin

from apps.shops.models import Shop, ShopStaff


class ActiveShopMiddleware(MiddlewareMixin):
    """Attach the authenticated user's verified active shop and membership to request."""

    def process_request(self, request):
        request.active_shop = None
        request.shop_membership = None
        request.user_shops = []

        # Skip database work for static/public media asset requests
        if request.path.startswith(("/static/", "/media/")):
            return

        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return

        memberships = list(
            ShopStaff.objects.select_related("shop", "shop__settings")
            .filter(user=user, is_active=True, shop__is_active=True)
            .order_by("shop__name")
        )

        # Auto-heal missing owner membership if user owns an active shop without a ShopStaff row
        if not memberships:
            owned_shops = list(
                Shop.objects.select_related("settings").filter(owner=user, is_active=True).order_by("name")
            )
            if owned_shops:
                for owned in owned_shops:
                    ShopStaff.objects.update_or_create(
                        shop=owned,
                        user=user,
                        defaults={"role": ShopStaff.StaffRole.OWNER, "is_active": True},
                    )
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

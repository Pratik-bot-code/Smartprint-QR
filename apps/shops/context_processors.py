def active_shop_context(request):
    return {
        "active_shop": getattr(request, "active_shop", None),
        "shop_membership": getattr(request, "shop_membership", None),
        "user_shops": getattr(request, "user_shops", []),
    }

from __future__ import annotations

from django.core.cache import cache
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.pricing.models import ExtraService, PaperSizeConfig, PricingRule, ShopPricingProfile
from apps.shops.models import Shop, ShopSettings


def public_shop_cache_key(slug: str) -> str:
    return f"smartprint:public_shop_portal:{slug}"


def invalidate_public_shop_cache_by_slug(slug: str) -> None:
    cache.delete("smartprint:landing_demo_shop")
    if slug:
        cache.delete(public_shop_cache_key(slug))


@receiver([post_save, post_delete], sender=Shop)
def _inv_shop(sender, instance, **kwargs):
    invalidate_public_shop_cache_by_slug(instance.slug)


@receiver([post_save, post_delete], sender=ShopSettings)
@receiver([post_save, post_delete], sender=ShopPricingProfile)
@receiver([post_save, post_delete], sender=PaperSizeConfig)
@receiver([post_save, post_delete], sender=PricingRule)
@receiver([post_save, post_delete], sender=ExtraService)
def _inv_shop_related(sender, instance, **kwargs):
    shop = getattr(instance, "shop", None)
    if shop is not None:
        invalidate_public_shop_cache_by_slug(shop.slug)

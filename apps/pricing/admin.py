from django.contrib import admin

from .models import ExtraService, PaperSizeConfig, PricingRule, ShopPricingProfile


@admin.register(ShopPricingProfile)
class ShopPricingProfileAdmin(admin.ModelAdmin):
    list_display = ("shop", "minimum_order_charge", "tax_percentage", "discount_percentage", "is_example_rates")


@admin.register(PaperSizeConfig)
class PaperSizeConfigAdmin(admin.ModelAdmin):
    list_display = ("shop", "code", "display_name", "supports_duplex", "is_enabled")
    list_filter = ("shop", "code", "is_enabled")


@admin.register(PricingRule)
class PricingRuleAdmin(admin.ModelAdmin):
    list_display = ("shop", "paper_size", "paper_type", "color_mode", "charge_unit", "single_side_price", "double_side_price", "is_active")
    list_filter = ("shop", "paper_size", "color_mode", "is_active")


@admin.register(ExtraService)
class ExtraServiceAdmin(admin.ModelAdmin):
    list_display = ("shop", "name", "price", "pricing_type", "is_active")
    list_filter = ("shop", "is_active")

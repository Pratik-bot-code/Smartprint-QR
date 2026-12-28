from django.contrib import admin

from .models import Shop, ShopQRCode, ShopSettings, ShopStaff, ShopSubscription, SubscriptionPlan


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "owner", "city", "is_active", "is_accepting_orders", "created_at")
    list_filter = ("is_active", "is_accepting_orders", "city")
    search_fields = ("name", "slug", "owner__username", "contact_email")


@admin.register(ShopSettings)
class ShopSettingsAdmin(admin.ModelAdmin):
    list_display = ("shop", "allow_cash_payment", "allow_upi_gateway", "auto_print_on_paid_upi", "document_retention_hours")


@admin.register(ShopStaff)
class ShopStaffAdmin(admin.ModelAdmin):
    list_display = ("shop", "user", "role", "is_active", "can_manage_orders", "can_confirm_cash")
    list_filter = ("role", "is_active")


@admin.register(ShopQRCode)
class ShopQRCodeAdmin(admin.ModelAdmin):
    list_display = ("shop", "target_url", "scan_count", "last_regenerated_at")


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "monthly_price_inr", "max_monthly_orders", "max_printers", "is_active")


@admin.register(ShopSubscription)
class ShopSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("shop", "plan", "status", "trial_ends_at", "orders_used_this_period")
    list_filter = ("status",)

from django.contrib import admin

from .models import Payment, PaymentTransaction


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("order", "shop", "method", "provider", "status", "amount", "paid_at")
    list_filter = ("method", "status", "provider", "shop")
    search_fields = ("order__order_number", "gateway_order_id", "gateway_payment_id", "manual_upi_reference")


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ("payment", "event_type", "external_event_id", "amount", "status", "created_at")
    list_filter = ("event_type", "status")

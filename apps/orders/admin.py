from django.contrib import admin

from .models import Order, OrderItem, OrderStatusHistory, PrintConfiguration


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("order_number", "shop", "customer_name", "status", "payment_method", "payment_status", "grand_total", "created_at")
    list_filter = ("status", "payment_method", "payment_status", "shop")
    search_fields = ("order_number", "customer_name", "customer_phone", "customer_email")


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "document_name_snapshot", "document_page_count", "line_total")


@admin.register(PrintConfiguration)
class PrintConfigurationAdmin(admin.ModelAdmin):
    list_display = ("order_item", "paper_size", "color_mode", "duplex_mode", "copies", "total_physical_sheets")


@admin.register(OrderStatusHistory)
class OrderStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("order", "from_status", "to_status", "changed_by", "created_at")

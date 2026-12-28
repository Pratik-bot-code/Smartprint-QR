from django.contrib import admin

from .models import PrintAgentDevice, Printer, PrintJob, PrintJobHistory


@admin.register(Printer)
class PrinterAdmin(admin.ModelAdmin):
    list_display = ("name", "shop", "is_default", "is_online", "supports_color", "supports_duplex", "last_seen_at")
    list_filter = ("shop", "is_online", "is_default")


@admin.register(PrintAgentDevice)
class PrintAgentDeviceAdmin(admin.ModelAdmin):
    list_display = ("device_name", "shop", "device_identifier", "is_active", "is_paused", "last_heartbeat_at")
    list_filter = ("shop", "is_active", "is_paused")


@admin.register(PrintJob)
class PrintJobAdmin(admin.ModelAdmin):
    list_display = ("idempotency_key", "shop", "order", "printer", "trigger_mode", "status", "outcome_verified_by_staff", "created_at")
    list_filter = ("shop", "status", "trigger_mode", "outcome_verified_by_staff")


@admin.register(PrintJobHistory)
class PrintJobHistoryAdmin(admin.ModelAdmin):
    list_display = ("print_job", "from_status", "to_status", "actor_label", "created_at")

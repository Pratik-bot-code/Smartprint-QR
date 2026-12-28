from django.contrib import admin

from .models import NotificationLog, NotificationTemplate


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ("shop", "event_key", "is_enabled")
    list_filter = ("shop", "event_key", "is_enabled")


@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    list_display = ("shop", "order", "channel", "event_key", "recipient", "status", "created_at")
    list_filter = ("channel", "status", "event_key", "shop")

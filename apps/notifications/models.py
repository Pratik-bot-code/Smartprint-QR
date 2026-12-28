from __future__ import annotations

from django.db import models

from apps.core.models import TimeStampedUUIDModel


class NotificationTemplate(TimeStampedUUIDModel):
    """Per-shop configurable notification templates (never exposing private files)."""

    class EventKey(models.TextChoices):
        ORDER_SUBMITTED = "order_submitted", "Order Submitted"
        ORDER_ACCEPTED = "order_accepted", "Order Accepted"
        ORDER_PROCESSING = "order_processing", "Printing in Progress"
        ORDER_READY = "order_ready", "Ready for Collection"
        ORDER_COMPLETED = "order_completed", "Order Completed"
        PAYMENT_CONFIRMED = "payment_confirmed", "Payment Confirmed"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="notification_templates")
    event_key = models.CharField(max_length=32, choices=EventKey.choices)
    subject_template = models.CharField(max_length=200)
    body_template = models.TextField()
    is_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "event_key"], name="uniq_shop_notif_template"),
        ]

    def __str__(self) -> str:
        return f"{self.shop.name} - {self.event_key}"


class NotificationLog(TimeStampedUUIDModel):
    """Log of in-app, email, and optional WhatsApp notifications."""

    class Channel(models.TextChoices):
        IN_APP = "in_app", "In-Website Banner/Tracker"
        EMAIL = "email", "Email"
        WHATSAPP = "whatsapp", "WhatsApp Business Cloud API"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="notifications")
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    channel = models.CharField(max_length=16, choices=Channel.choices)
    recipient = models.CharField(max_length=160, blank=True, default="")
    event_key = models.CharField(max_length=32)
    subject = models.CharField(max_length=200, blank=True, default="")
    message_body = models.TextField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    provider_response = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"[{self.channel}] {self.event_key} -> {self.status}"

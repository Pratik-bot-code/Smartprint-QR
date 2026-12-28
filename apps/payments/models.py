from __future__ import annotations

from decimal import Decimal
from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Payment(TimeStampedUUIDModel):
    """Tracks UPI gateway, manual UPI QR, and Cash payment state for an order."""

    class Method(models.TextChoices):
        UPI_GATEWAY = "upi_gateway", "UPI (Verified Gateway)"
        STATIC_UPI_QR = "static_upi_qr", "Shop UPI QR (Manual)"
        CASH = "cash", "Cash at Counter"

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        PENDING = "pending", "Pending Gateway Payment"
        PENDING_VERIFICATION = "pending_verification", "Pending Staff Verification"
        PAID = "paid", "Paid (Verified)"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="payments")
    order = models.OneToOneField("orders.Order", on_delete=models.CASCADE, related_name="payment")
    method = models.CharField(max_length=24, choices=Method.choices)
    provider = models.CharField(max_length=40, default="cash_counter")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CREATED, db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=8, default="INR")

    gateway_order_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    gateway_payment_id = models.CharField(max_length=120, blank=True, null=True, unique=True)
    gateway_signature = models.CharField(max_length=255, blank=True, default="")
    manual_upi_reference = models.CharField(max_length=100, blank=True, default="")

    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_payments",
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    refund_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    refunded_at = models.DateTimeField(null=True, blank=True)
    raw_gateway_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"]),
            models.Index(fields=["shop", "method", "status"]),
        ]

    def __str__(self) -> str:
        return f"Payment {self.order.order_number} [{self.method}: {self.status}]"


class PaymentTransaction(TimeStampedUUIDModel):
    """Append-only ledger of payment gateway callbacks, webhooks, and staff confirmations."""

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="transactions")
    event_type = models.CharField(max_length=60)
    external_event_id = models.CharField(max_length=120, blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=40)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["payment", "external_event_id"],
                condition=models.Q(external_event_id__isnull=False),
                name="uniq_payment_external_event",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.payment.order.order_number} - {self.event_type} ({self.status})"

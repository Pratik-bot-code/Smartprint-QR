from __future__ import annotations

from decimal import Decimal
import secrets
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedUUIDModel
from apps.core.security import generate_secure_token
from apps.pricing.models import ColorMode, PaperSizeCode, PaperType


def generate_order_number() -> str:
    today = timezone.localdate().strftime("%Y%m%d")
    suffix = secrets.token_hex(3).upper()
    return f"SP-{today}-{suffix}"


class Order(TimeStampedUUIDModel):
    """Customer printing order with server-calculated totals and immutable pricing snapshot."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        PROCESSING = "processing", "Processing / Printing"
        READY = "ready", "Ready for Collection"
        COMPLETED = "completed", "Completed"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    class PaymentMethod(models.TextChoices):
        UPI_GATEWAY = "upi_gateway", "UPI (Verified Gateway)"
        STATIC_UPI_QR = "static_upi_qr", "Shop UPI QR (Manual Verification)"
        CASH = "cash", "Cash at Counter"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PENDING_VERIFICATION = "pending_verification", "Pending Verification"
        PAID = "paid", "Paid (Verified)"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="orders")
    order_number = models.CharField(max_length=32, unique=True, default=generate_order_number, db_index=True)
    tracking_token = models.CharField(max_length=80, unique=True, editable=False, db_index=True)
    customer_session_token = models.CharField(max_length=100, db_index=True)
    idempotency_key = models.CharField(max_length=80, blank=True, null=True)

    customer_name = models.CharField(max_length=120)
    customer_phone = models.CharField(max_length=20, blank=True, default="")
    customer_email = models.EmailField(blank=True, default="")
    customer_notes = models.TextField(blank=True, default="")

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment_method = models.CharField(max_length=24, choices=PaymentMethod.choices, default=PaymentMethod.CASH)
    payment_status = models.CharField(
        max_length=24,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        db_index=True,
    )

    items_subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    minimum_order_adjustment = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    grand_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    total_physical_sheets = models.PositiveIntegerField(default=0)
    total_printed_sides = models.PositiveIntegerField(default=0)
    price_snapshot = models.JSONField(default=dict, blank=True)

    accepted_at = models.DateTimeField(null=True, blank=True)
    processing_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_orders",
    )
    rejection_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_shop_order_idempotency",
            ),
        ]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"]),
            models.Index(fields=["shop", "payment_status", "created_at"]),
            models.Index(fields=["shop", "customer_phone"]),
            models.Index(fields=["shop", "customer_email"]),
        ]

    def save(self, *args, **kwargs):
        if not self.tracking_token:
            self.tracking_token = generate_secure_token(24)
        super().save(*args, **kwargs)

    @property
    def is_approved_for_printing(self) -> bool:
        """
        Never print unapproved customer documents.
        Approved when order is accepted/processing AND either payment is verified PAID
        or staff explicitly accepted/approved the order.
        """
        if self.status in {self.Status.REJECTED, self.Status.CANCELLED}:
            return False
        if self.payment_status == self.PaymentStatus.PAID and self.status in {
            self.Status.PENDING,
            self.Status.ACCEPTED,
            self.Status.PROCESSING,
        }:
            # Note: PENDING paid UPI orders only auto-queue if shop allows auto_print_on_paid_upi
            return self.status in {self.Status.ACCEPTED, self.Status.PROCESSING}
        return self.status in {self.Status.ACCEPTED, self.Status.PROCESSING}

    def __str__(self) -> str:
        return f"{self.order_number} ({self.shop.name} - INR {self.grand_total})"


class OrderItem(TimeStampedUUIDModel):
    """Single uploaded document within an order paired with its frozen pricing snapshot."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    document = models.ForeignKey(
        "documents.UploadedDocument",
        on_delete=models.PROTECT,
        related_name="order_items",
    )
    document_name_snapshot = models.CharField(max_length=255)
    document_page_count = models.PositiveIntegerField(default=1)

    print_subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    extras_subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    line_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    extra_services_snapshot = models.JSONField(default=list, blank=True)
    pricing_rule_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.order.order_number} - {self.document_name_snapshot}"


class PrintConfiguration(TimeStampedUUIDModel):
    """Complete print preferences preserved from checkout through physical printing."""

    class DuplexMode(models.TextChoices):
        SINGLE = "single", "Single-Sided"
        DOUBLE = "double", "Double-Sided"

    class Orientation(models.TextChoices):
        PORTRAIT = "portrait", "Portrait"
        LANDSCAPE = "landscape", "Landscape"

    class PageSelectionMode(models.TextChoices):
        ALL = "all", "All Pages"
        RANGE = "range", "Custom Page Range"
        ODD = "odd", "Odd Pages Only"
        EVEN = "even", "Even Pages Only"

    order_item = models.OneToOneField(OrderItem, on_delete=models.CASCADE, related_name="config")
    paper_size = models.CharField(max_length=20, choices=PaperSizeCode.choices, default=PaperSizeCode.A4)
    paper_type = models.CharField(max_length=20, choices=PaperType.choices, default=PaperType.STANDARD)
    color_mode = models.CharField(max_length=10, choices=ColorMode.choices, default=ColorMode.BW)
    duplex_mode = models.CharField(max_length=12, choices=DuplexMode.choices, default=DuplexMode.SINGLE)
    orientation = models.CharField(max_length=12, choices=Orientation.choices, default=Orientation.PORTRAIT)
    copies = models.PositiveIntegerField(default=1)
    page_selection_mode = models.CharField(
        max_length=12,
        choices=PageSelectionMode.choices,
        default=PageSelectionMode.ALL,
    )
    page_range_text = models.CharField(max_length=120, blank=True, default="")
    resolved_pages = models.JSONField(default=list, blank=True)
    pages_per_sheet = models.PositiveSmallIntegerField(default=1)

    printed_sides_per_copy = models.PositiveIntegerField(default=1)
    physical_sheets_per_copy = models.PositiveIntegerField(default=1)
    total_printed_sides = models.PositiveIntegerField(default=1)
    total_physical_sheets = models.PositiveIntegerField(default=1)

    def __str__(self) -> str:
        return (
            f"{self.paper_size} {self.color_mode} {self.duplex_mode} "
            f"x{self.copies} ({len(self.resolved_pages)}p)"
        )


class OrderStatusHistory(TimeStampedUUIDModel):
    """Audit trail of order lifecycle state changes."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=20, blank=True, default="")
    to_status = models.CharField(max_length=20)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.order.order_number}: {self.from_status} -> {self.to_status}"

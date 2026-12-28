from __future__ import annotations

from datetime import timedelta
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import TimeStampedUUIDModel
from apps.core.security import generate_secure_token


def default_opening_hours() -> dict:
    return {
        "Monday": "09:00 - 21:00",
        "Tuesday": "09:00 - 21:00",
        "Wednesday": "09:00 - 21:00",
        "Thursday": "09:00 - 21:00",
        "Friday": "09:00 - 21:00",
        "Saturday": "09:30 - 20:30",
        "Sunday": "Closed",
    }


def default_paper_sizes() -> list[str]:
    return ["A4", "A3", "A5", "LEGAL", "PHOTO_4X6", "PHOTO_A4"]


def default_services() -> list[str]:
    return [
        "Black & White Document Printing",
        "Full Colour Document Printing",
        "Passport & Visa Photos",
        "4x6 & A4 Photo Sheets",
        "Aadhaar / PAN Card Print Layout",
    ]


class Shop(TimeStampedUUIDModel):
    """Tenant entity representing an independent printing shop."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_shops",
    )
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=160, unique=True)
    public_token = models.CharField(max_length=64, unique=True, db_index=True, editable=False)
    logo = models.ImageField(upload_to="shop_logos/", blank=True, null=True)
    tagline = models.CharField(max_length=200, blank=True, default="Fast, Reliable QR Printing")
    description = models.TextField(blank=True, default="")
    address_line1 = models.CharField(max_length=200, blank=True, default="")
    address_line2 = models.CharField(max_length=200, blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    state = models.CharField(max_length=100, blank=True, default="")
    pincode = models.CharField(max_length=20, blank=True, default="")
    country = models.CharField(max_length=80, default="India")
    contact_phone = models.CharField(max_length=20, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    gst_number = models.CharField(max_length=32, blank=True, default="")
    opening_hours = models.JSONField(default=default_opening_hours, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_accepting_orders = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["slug", "is_active"]),
            models.Index(fields=["public_token", "is_active"]),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "print-shop"
            candidate = base[:140]
            counter = 1
            while Shop.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                counter += 1
                candidate = f"{base[:130]}-{counter}"
            self.slug = candidate
        if not self.public_token:
            self.public_token = generate_secure_token(18)
        super().save(*args, **kwargs)

    @property
    def full_address(self) -> str:
        parts = [self.address_line1, self.address_line2, self.city, self.state, self.pincode]
        return ", ".join(p for p in parts if p)

    def __str__(self) -> str:
        return self.name


class ShopSettings(TimeStampedUUIDModel):
    """Configurable per-shop operational, payment, retention, and printing rules."""

    shop = models.OneToOneField(Shop, on_delete=models.CASCADE, related_name="settings")
    allow_cash_payment = models.BooleanField(default=True)
    allow_upi_gateway = models.BooleanField(default=True)
    allow_static_upi_qr = models.BooleanField(default=True)
    static_upi_id = models.CharField(max_length=120, blank=True, default="")
    static_upi_payee_name = models.CharField(max_length=120, blank=True, default="")
    static_upi_qr_image = models.ImageField(upload_to="shop_upi_qr/", blank=True, null=True)

    auto_print_on_paid_upi = models.BooleanField(
        default=False,
        help_text="Automatically queue verified UPI-paid orders for the connected Windows Print Agent.",
    )
    require_staff_approval_for_cash = models.BooleanField(
        default=True,
        help_text="Cash orders never auto-print until staff confirms cash or explicitly approves.",
    )

    document_retention_hours = models.PositiveIntegerField(default=24)
    max_upload_file_size_mb = models.PositiveIntegerField(default=25)
    supported_paper_sizes = models.JSONField(default=default_paper_sizes, blank=True)
    supported_services = models.JSONField(default=default_services, blank=True)
    currency = models.CharField(max_length=8, default="INR")

    notify_customer_email = models.BooleanField(default=True)
    notify_customer_whatsapp = models.BooleanField(default=False)
    notify_shop_email = models.EmailField(blank=True, default="")

    def __str__(self) -> str:
        return f"Settings: {self.shop.name}"


class ShopStaff(TimeStampedUUIDModel):
    """Role-based staff membership isolating each shop's administration."""

    class StaffRole(models.TextChoices):
        OWNER = "owner", "Owner"
        MANAGER = "manager", "Manager"
        OPERATOR = "operator", "Print Operator"
        CASHIER = "cashier", "Cashier"

    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="staff_members")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="shop_memberships",
    )
    role = models.CharField(max_length=20, choices=StaffRole.choices, default=StaffRole.OPERATOR)
    can_manage_orders = models.BooleanField(default=True)
    can_confirm_cash = models.BooleanField(default=True)
    can_manage_pricing = models.BooleanField(default=False)
    can_manage_printers = models.BooleanField(default=True)
    can_manage_staff = models.BooleanField(default=False)
    can_view_reports = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "user"], name="uniq_shop_staff_user"),
        ]
        indexes = [
            models.Index(fields=["user", "is_active"]),
        ]

    def save(self, *args, **kwargs):
        if self.role == self.StaffRole.OWNER:
            self.can_manage_orders = True
            self.can_confirm_cash = True
            self.can_manage_pricing = True
            self.can_manage_printers = True
            self.can_manage_staff = True
            self.can_view_reports = True
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.user.username} @ {self.shop.name} ({self.role})"


class ShopQRCode(TimeStampedUUIDModel):
    """Unique shop QR code and printable counter standee poster."""

    shop = models.OneToOneField(Shop, on_delete=models.CASCADE, related_name="qr_code")
    target_url = models.URLField(max_length=500)
    qr_image = models.ImageField(upload_to="shop_qr_codes/", blank=True, null=True)
    poster_pdf = models.FileField(upload_to="shop_qr_posters/", blank=True, null=True)
    scan_count = models.PositiveIntegerField(default=0)
    last_regenerated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"QR for {self.shop.name}"


class SubscriptionPlan(TimeStampedUUIDModel):
    """Commercial SaaS subscription plan (strictly separate from customer print payments)."""

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    monthly_price_inr = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    max_monthly_orders = models.PositiveIntegerField(default=500)
    max_printers = models.PositiveIntegerField(default=2)
    max_staff_accounts = models.PositiveIntegerField(default=3)
    features = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_default_trial = models.BooleanField(default=False)

    class Meta:
        ordering = ["monthly_price_inr"]

    def __str__(self) -> str:
        return f"{self.name} (INR {self.monthly_price_inr}/mo)"


def default_trial_end():
    return timezone.now() + timedelta(days=14)


class ShopSubscription(TimeStampedUUIDModel):
    """Subscription lifecycle state for a printing shop."""

    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past Due"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    shop = models.OneToOneField(Shop, on_delete=models.CASCADE, related_name="subscription")
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TRIALING)
    trial_ends_at = models.DateTimeField(default=default_trial_end)
    current_period_start = models.DateTimeField(default=timezone.now)
    current_period_end = models.DateTimeField(default=default_trial_end)
    orders_used_this_period = models.PositiveIntegerField(default=0)
    billing_note = models.CharField(max_length=255, blank=True, default="14-day Free Trial (SaaS billing inactive)")

    def is_within_limits(self) -> bool:
        if self.status in {self.Status.CANCELLED, self.Status.EXPIRED}:
            return False
        if self.status == self.Status.TRIALING and timezone.now() > self.trial_ends_at:
            return False
        return self.orders_used_this_period < self.plan.max_monthly_orders

    def __str__(self) -> str:
        return f"{self.shop.name} - {self.plan.name} ({self.status})"

from __future__ import annotations

import re
import uuid
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


def normalize_phone(raw_phone: str) -> str:
    """Normalize phone numbers to digits (keeping leading +91 or 10-digit canonical form)."""
    digits = re.sub(r"\D+", "", raw_phone or "")
    if not digits:
        return ""
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"+91{digits[1:]}"
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}"


class TimeStampedUUIDModel(models.Model):
    """Abstract base model with UUID primary key and audit timestamps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class User(AbstractUser):
    """Platform user supporting shop owners, staff, platform admins, and optional customer accounts."""

    class Role(models.TextChoices):
        PLATFORM_ADMIN = "platform_admin", "Platform Admin"
        SHOP_OWNER = "shop_owner", "Shop Owner"
        SHOP_STAFF = "shop_staff", "Shop Staff"
        CUSTOMER = "customer", "Customer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=20, blank=True, default="")
    normalized_phone = models.CharField(max_length=20, blank=True, default="", db_index=True)
    role = models.CharField(max_length=24, choices=Role.choices, default=Role.SHOP_OWNER)
    is_email_verified = models.BooleanField(default=False)

    REQUIRED_FIELDS = ["email"]

    class Meta:
        ordering = ["-date_joined"]
        indexes = [
            models.Index(fields=["role", "is_active"]),
        ]

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        self.normalized_phone = normalize_phone(self.phone)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.username} ({self.get_role_display()})"


class AuditLog(TimeStampedUUIDModel):
    """Immutable security and operational audit trail scoped per shop when applicable."""

    class ActorType(models.TextChoices):
        USER = "user", "Authenticated User"
        AGENT = "agent", "Print Agent Device"
        WEBHOOK = "webhook", "Payment Webhook"
        CUSTOMER = "customer", "Customer Session"
        SYSTEM = "system", "Background System"

    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    actor_type = models.CharField(max_length=20, choices=ActorType.choices, default=ActorType.USER)
    action = models.CharField(max_length=120, db_index=True)
    target_type = models.CharField(max_length=80, blank=True, default="")
    target_id = models.CharField(max_length=80, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["shop", "created_at"]),
            models.Index(fields=["action", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.action} ({self.target_type}:{self.target_id})"

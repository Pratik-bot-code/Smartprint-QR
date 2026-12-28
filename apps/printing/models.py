from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedUUIDModel


class Printer(TimeStampedUUIDModel):
    """Physical or virtual Windows printer discovered by a shop's Print Agent."""

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="printers")
    name = models.CharField(max_length=150)
    driver_name = models.CharField(max_length=150, blank=True, default="")
    port_name = models.CharField(max_length=100, blank=True, default="")
    is_default = models.BooleanField(default=False)
    is_online = models.BooleanField(default=True)
    status_message = models.CharField(max_length=200, default="Ready")
    supports_color = models.BooleanField(default=True)
    supports_duplex = models.BooleanField(default=False)
    supported_paper_sizes = models.JSONField(default=list, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "name"], name="uniq_shop_printer_name"),
        ]
        ordering = ["-is_default", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.shop.name})"


class PrintAgentDevice(TimeStampedUUIDModel):
    """Authenticated Windows Print Agent / Desktop device linked to a shop."""

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="print_agents")
    device_name = models.CharField(max_length=120)
    device_identifier = models.CharField(max_length=80, unique=True, db_index=True)
    token_hash = models.CharField(max_length=128)
    previous_token_hash = models.CharField(max_length=128, blank=True, default="")
    token_rotated_at = models.DateTimeField(default=timezone.now)
    is_active = models.BooleanField(default=True)
    is_paused = models.BooleanField(default=False)
    agent_version = models.CharField(max_length=40, blank=True, default="1.0.0")
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["device_name"]

    def __str__(self) -> str:
        return f"{self.device_name} ({self.shop.name})"


class PrintJob(TimeStampedUUIDModel):
    """
    Individual printable job for an OrderItem with strict duplicate-print prevention.
    Distinguishes spooled vs physically completed vs staff-confirmed jobs.
    """

    class TriggerMode(models.TextChoices):
        AUTO = "auto", "Automatic"
        MANUAL = "manual", "Manual"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        ASSIGNED = "assigned", "Assigned to Agent"
        DOWNLOADED = "downloaded", "Downloaded by Agent"
        SUBMITTED_TO_SPOOLER = "submitted_to_spooler", "Submitted to Windows Spooler"
        SPOOLED = "spooled", "Spooled on Printer"
        COMPLETED = "completed", "Completed"
        NEEDS_VERIFICATION = "needs_verification", "Uncertain Outcome - Staff Verification Required"
        FAILED = "failed", "Failed"
        PAUSED = "paused", "Paused"
        CANCELLED = "cancelled", "Cancelled"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="print_jobs")
    order = models.ForeignKey("orders.Order", on_delete=models.CASCADE, related_name="print_jobs")
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.CASCADE, related_name="print_jobs")
    printer = models.ForeignKey(Printer, on_delete=models.SET_NULL, null=True, blank=True, related_name="jobs")
    agent_device = models.ForeignKey(
        PrintAgentDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="jobs",
    )

    trigger_mode = models.CharField(max_length=12, choices=TriggerMode.choices, default=TriggerMode.MANUAL)
    status = models.CharField(max_length=28, choices=Status.choices, default=Status.QUEUED, db_index=True)
    attempt_number = models.PositiveIntegerField(default=1)
    idempotency_key = models.CharField(max_length=120, unique=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    windows_spool_job_id = models.CharField(max_length=64, blank=True, default="")

    outcome_verified_by_staff = models.BooleanField(default=False)
    staff_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_print_jobs",
    )
    staff_verified_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"]),
            models.Index(fields=["order", "status"]),
        ]

    @property
    def can_retry_safely(self) -> bool:
        """Prevent blind retries when physical print outcome may already have happened."""
        if self.status == self.Status.FAILED:
            return True
        if self.status == self.Status.NEEDS_VERIFICATION:
            return self.outcome_verified_by_staff
        return False

    def __str__(self) -> str:
        return f"Job {self.idempotency_key} [{self.status}]"


class PrintJobHistory(TimeStampedUUIDModel):
    """Detailed state transition log for each print job."""

    print_job = models.ForeignKey(PrintJob, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=28, blank=True, default="")
    to_status = models.CharField(max_length=28)
    actor_label = models.CharField(max_length=120, default="system")
    message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.print_job.idempotency_key}: {self.from_status} -> {self.to_status}"

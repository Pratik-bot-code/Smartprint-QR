from __future__ import annotations

from datetime import timedelta
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedUUIDModel


def default_expiry():
    return timezone.now() + timedelta(hours=getattr(settings, "DEFAULT_DOCUMENT_RETENTION_HOURS", 24))


class UploadedDocument(TimeStampedUUIDModel):
    """Privately stored customer document or image with validated metadata."""

    class FileType(models.TextChoices):
        PDF = "pdf", "PDF Document"
        JPG = "jpg", "JPEG Image"
        PNG = "png", "PNG Image"

    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        VALIDATED = "validated", "Validated"
        ATTACHED = "attached_to_order", "Attached to Order"
        DELETED = "deleted", "Deleted by Retention Policy"
        CORRUPT = "corrupt", "Corrupt / Rejected"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="documents")
    customer_session_token = models.CharField(max_length=100, db_index=True)
    original_filename = models.CharField(max_length=255)
    stored_relative_path = models.CharField(max_length=500)
    edited_relative_path = models.CharField(max_length=500, blank=True, default="")
    preview_relative_path = models.CharField(max_length=500, blank=True, default="")

    file_type = models.CharField(max_length=10, choices=FileType.choices)
    mime_type = models.CharField(max_length=80)
    file_size_bytes = models.BigIntegerField(default=0)
    sha256_hash = models.CharField(max_length=64, db_index=True)

    page_count = models.PositiveIntegerField(default=1)
    image_width = models.PositiveIntegerField(null=True, blank=True)
    image_height = models.PositiveIntegerField(null=True, blank=True)
    rotation_degrees = models.SmallIntegerField(default=0)

    is_passport_or_photo_edit = models.BooleanField(default=False)
    edit_metadata = models.JSONField(default=dict, blank=True)

    status = models.CharField(max_length=24, choices=Status.choices, default=Status.UPLOADED, db_index=True)
    expires_at = models.DateTimeField(default=default_expiry, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["shop", "customer_session_token", "status"]),
            models.Index(fields=["status", "expires_at"]),
        ]

    @property
    def effective_relative_path(self) -> str:
        return self.edited_relative_path or self.stored_relative_path

    def __str__(self) -> str:
        return f"{self.original_filename} ({self.file_type}, {self.page_count}p)"


class DocumentPage(TimeStampedUUIDModel):
    """Per-page dimensions and preview cache for multi-page PDFs or documents."""

    document = models.ForeignKey(UploadedDocument, on_delete=models.CASCADE, related_name="pages")
    page_number = models.PositiveIntegerField()
    width_pt = models.FloatField(default=0.0)
    height_pt = models.FloatField(default=0.0)
    preview_relative_path = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["page_number"]
        constraints = [
            models.UniqueConstraint(fields=["document", "page_number"], name="uniq_document_page_num"),
        ]

    def __str__(self) -> str:
        return f"{self.document.original_filename} - Page {self.page_number}"

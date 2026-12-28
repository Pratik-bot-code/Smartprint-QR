from __future__ import annotations

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from apps.documents.models import UploadedDocument
from apps.documents.services import delete_document_files


@shared_task
def cleanup_expired_documents_task() -> int:
    """
    Delete expired draft documents or documents belonging to completed/cancelled/rejected orders.
    Never deletes files for active pending/printing orders.
    """
    now = timezone.now()
    expired_qs = UploadedDocument.objects.filter(
        expires_at__lte=now,
    ).exclude(status=UploadedDocument.Status.DELETED)

    deleted_count = 0
    for doc in expired_qs.iterator():
        # Check if attached to any active order
        has_active_order = doc.order_items.filter(
            Q(order__status__in=["pending", "accepted", "processing", "ready"])
        ).exists()
        if has_active_order:
            continue
        delete_document_files(doc)
        deleted_count += 1
    return deleted_count

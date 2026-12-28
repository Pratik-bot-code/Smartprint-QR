from __future__ import annotations

from celery import shared_task
from django.utils import timezone

from apps.printing.models import PrintJob
from apps.printing.services import transition_print_job


@shared_task
def expire_stale_leases_task() -> int:
    """
    If an agent dies after downloading/submitting to spooler, NEVER blindly re-queue
    because pages may have already printed. Move to NEEDS_VERIFICATION; only ASSIGNED
    (not yet downloaded) returns safely to QUEUED.
    """
    now = timezone.now()
    stale_jobs = PrintJob.objects.filter(
        lease_expires_at__isnull=False,
        lease_expires_at__lte=now,
        status__in=[
            PrintJob.Status.ASSIGNED,
            PrintJob.Status.DOWNLOADED,
            PrintJob.Status.SUBMITTED_TO_SPOOLER,
            PrintJob.Status.SPOOLED,
        ],
    )
    count = 0
    for job in stale_jobs:
        if job.status == PrintJob.Status.ASSIGNED:
            transition_print_job(
                job,
                new_status=PrintJob.Status.QUEUED,
                actor_label="system:lease_expiry",
                message="Agent lease expired before download; safely returned to queue.",
            )
        else:
            transition_print_job(
                job,
                new_status=PrintJob.Status.NEEDS_VERIFICATION,
                actor_label="system:lease_expiry",
                message="Agent disconnected after download/spooling; staff verification required before retry.",
            )
        count += 1
    return count

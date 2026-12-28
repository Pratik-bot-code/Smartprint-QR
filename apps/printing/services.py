from __future__ import annotations

from datetime import timedelta
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.core.audit import record_audit
from apps.core.security import generate_secure_token, hash_token
from apps.orders.models import Order, OrderItem
from apps.printing.models import PrintAgentDevice, Printer, PrintJob, PrintJobHistory
from apps.shops.models import Shop


LEASE_DURATION_SECONDS = 180


class PrintWorkflowError(ValueError):
    """Raised when a print job cannot be queued, claimed, or retried safely."""


def register_or_issue_agent_credentials(
    *,
    shop: Shop,
    device_name: str,
    device_identifier: str | None = None,
    actor=None,
    request=None,
) -> tuple[PrintAgentDevice, str]:
    """Create a PrintAgentDevice and return (device, raw_token_shown_once)."""
    raw_token = generate_secure_token(32)
    identifier = device_identifier or f"agent-{generate_secure_token(8)}"
    device, created = PrintAgentDevice.objects.update_or_create(
        device_identifier=identifier,
        defaults={
            "shop": shop,
            "device_name": device_name[:120],
            "token_hash": hash_token(raw_token),
            "previous_token_hash": "",
            "token_rotated_at": timezone.now(),
            "is_active": True,
        },
    )
    record_audit(
        action="agent.credentials_issued" if created else "agent.credentials_reset",
        shop=shop,
        actor=actor,
        target_type="PrintAgentDevice",
        target_id=device.id,
        request=request,
        metadata={"device_name": device.device_name, "device_identifier": device.device_identifier},
    )
    return device, raw_token


def rotate_agent_token(device: PrintAgentDevice, request=None) -> str:
    """Rotate device bearer token while retaining previous_token_hash briefly for safe transition."""
    new_raw = generate_secure_token(32)
    device.previous_token_hash = device.token_hash
    device.token_hash = hash_token(new_raw)
    device.token_rotated_at = timezone.now()
    device.save(update_fields=["previous_token_hash", "token_hash", "token_rotated_at", "updated_at"])
    record_audit(
        action="agent.token_rotated",
        shop=device.shop,
        actor_type=AuditLog.ActorType.AGENT,
        target_type="PrintAgentDevice",
        target_id=device.id,
        request=request,
    )
    return new_raw


def _select_printer_for_item(shop: Shop, item: OrderItem, preferred_printer: Printer | None = None) -> Printer | None:
    if preferred_printer is not None:
        return preferred_printer
    cfg = getattr(item, "config", None)
    printers = list(Printer.objects.filter(shop=shop, is_online=True).order_by("-is_default", "name"))
    if not printers:
        printers = list(Printer.objects.filter(shop=shop).order_by("-is_default", "name"))
    if not printers:
        return None

    if cfg:
        # Prefer printer matching colour and duplex capabilities
        for p in printers:
            if cfg.color_mode == "color" and not p.supports_color:
                continue
            if cfg.duplex_mode == "double" and not p.supports_duplex:
                continue
            if p.supported_paper_sizes and cfg.paper_size not in p.supported_paper_sizes:
                continue
            return p
    return printers[0]


@transaction.atomic
def queue_print_jobs_for_order(
    order: Order,
    *,
    trigger_mode: str = PrintJob.TriggerMode.MANUAL,
    printer: Printer | None = None,
    actor_label: str = "system",
) -> list[PrintJob]:
    """
    Create PrintJobs for an approved order, preventing duplicate jobs for already-active/completed items.
    """
    if not order.is_approved_for_printing:
        raise PrintWorkflowError("Order is not approved for printing yet.")

    created_jobs: list[PrintJob] = []
    for item in order.items.select_related("config").all():
        # Block duplicate print job if item already has an active, spooled, unverified, or completed job
        blocking_exists = PrintJob.objects.filter(
            order_item=item,
            status__in=[
                PrintJob.Status.QUEUED,
                PrintJob.Status.ASSIGNED,
                PrintJob.Status.DOWNLOADED,
                PrintJob.Status.SUBMITTED_TO_SPOOLER,
                PrintJob.Status.SPOOLED,
                PrintJob.Status.COMPLETED,
                PrintJob.Status.NEEDS_VERIFICATION,
                PrintJob.Status.PAUSED,
            ],
        ).exists()
        if blocking_exists:
            continue

        last_attempt = (
            PrintJob.objects.filter(order_item=item)
            .order_by("-attempt_number")
            .values_list("attempt_number", flat=True)
            .first()
            or 0
        )
        attempt = last_attempt + 1
        chosen_printer = _select_printer_for_item(order.shop, item, preferred_printer=printer)
        job = PrintJob.objects.create(
            shop=order.shop,
            order=order,
            order_item=item,
            printer=chosen_printer,
            trigger_mode=trigger_mode,
            status=PrintJob.Status.QUEUED,
            attempt_number=attempt,
            idempotency_key=f"{item.id}:v{attempt}",
        )
        PrintJobHistory.objects.create(
            print_job=job,
            from_status="",
            to_status=PrintJob.Status.QUEUED,
            actor_label=actor_label,
            message=f"Queued ({trigger_mode}) for printer {chosen_printer.name if chosen_printer else 'default'}",
        )
        created_jobs.append(job)
    return created_jobs


@transaction.atomic
def claim_next_queued_jobs(device: PrintAgentDevice, limit: int = 5) -> list[PrintJob]:
    """Claim queued jobs atomically with a lease so no two agents print the same job."""
    if not device.is_active or device.is_paused:
        return []

    now = timezone.now()
    lease_until = now + timedelta(seconds=LEASE_DURATION_SECONDS)
    jobs = list(
        PrintJob.objects.select_for_update()
        .select_related("order", "order_item", "order_item__document", "order_item__config", "printer")
        .filter(
            shop=device.shop,
            status=PrintJob.Status.QUEUED,
            order__status__in=[Order.Status.ACCEPTED, Order.Status.PROCESSING],
        )
        .order_by("created_at")[:limit]
    )
    for job in jobs:
        job.status = PrintJob.Status.ASSIGNED
        job.agent_device = device
        job.lease_expires_at = lease_until
        job.save(update_fields=["status", "agent_device", "lease_expires_at", "updated_at"])
        PrintJobHistory.objects.create(
            print_job=job,
            from_status=PrintJob.Status.QUEUED,
            to_status=PrintJob.Status.ASSIGNED,
            actor_label=f"agent:{device.device_identifier}",
            message=f"Claimed with lease until {lease_until.isoformat()}",
        )
    return jobs


@transaction.atomic
def transition_print_job(
    job: PrintJob,
    *,
    new_status: str,
    actor_label: str,
    message: str = "",
    windows_spool_job_id: str = "",
    error_message: str = "",
) -> PrintJob:
    """Safely update a PrintJob state and record PrintJobHistory."""
    old_status = job.status
    if old_status == new_status:
        return job

    job.status = new_status
    if windows_spool_job_id:
        job.windows_spool_job_id = windows_spool_job_id[:64]
    if error_message:
        job.error_message = error_message
    if new_status in {
        PrintJob.Status.COMPLETED,
        PrintJob.Status.FAILED,
        PrintJob.Status.CANCELLED,
        PrintJob.Status.NEEDS_VERIFICATION,
    }:
        job.lease_expires_at = None

    job.save()
    PrintJobHistory.objects.create(
        print_job=job,
        from_status=old_status,
        to_status=new_status,
        actor_label=actor_label,
        message=message,
    )

    # Sync Order status cleanly
    order = job.order
    if new_status in {PrintJob.Status.SUBMITTED_TO_SPOOLER, PrintJob.Status.SPOOLED} and order.status == Order.Status.ACCEPTED:
        order.status = Order.Status.PROCESSING
        order.processing_at = timezone.now()
        order.save(update_fields=["status", "processing_at", "updated_at"])
    elif new_status == PrintJob.Status.COMPLETED:
        # Mark order ready if all items have a completed print job
        all_done = not order.print_jobs.exclude(
            status__in=[PrintJob.Status.COMPLETED, PrintJob.Status.CANCELLED]
        ).exists()
        if all_done and order.status in {Order.Status.ACCEPTED, Order.Status.PROCESSING}:
            order.status = Order.Status.READY
            order.ready_at = timezone.now()
            order.save(update_fields=["status", "ready_at", "updated_at"])
            from apps.notifications.models import NotificationTemplate
            from apps.notifications.services import dispatch_order_notification

            dispatch_order_notification(order, NotificationTemplate.EventKey.ORDER_READY)

    return job


@transaction.atomic
def staff_verify_and_retry_job(
    job: PrintJob,
    *,
    staff_user,
    did_physical_print_succeed: bool,
    note: str = "",
) -> PrintJob:
    """
    Required when a job is in NEEDS_VERIFICATION (or SPOOLED with uncertain physical outcome):
    - If physical pages came out OK -> mark COMPLETED and staff verified.
    - If physical pages did NOT print -> mark verified & queue a fresh retry attempt.
    """
    if did_physical_print_succeed:
        job.outcome_verified_by_staff = True
        job.staff_verified_by = staff_user
        job.staff_verified_at = timezone.now()
        job.save(update_fields=["outcome_verified_by_staff", "staff_verified_by", "staff_verified_at", "updated_at"])
        return transition_print_job(
            job,
            new_status=PrintJob.Status.COMPLETED,
            actor_label=f"staff:{staff_user.username}",
            message=note or "Staff verified physical print completed.",
        )

    # Physical print did not complete; close old job as FAILED(verified) and queue new attempt
    job.outcome_verified_by_staff = True
    job.staff_verified_by = staff_user
    job.staff_verified_at = timezone.now()
    job.save(update_fields=["outcome_verified_by_staff", "staff_verified_by", "staff_verified_at", "updated_at"])
    transition_print_job(
        job,
        new_status=PrintJob.Status.FAILED,
        actor_label=f"staff:{staff_user.username}",
        message=note or "Staff verified physical print failed; creating retry job.",
    )
    new_jobs = queue_print_jobs_for_order(
        job.order,
        trigger_mode=PrintJob.TriggerMode.MANUAL,
        printer=job.printer,
        actor_label=f"staff:{staff_user.username}",
    )
    return new_jobs[0] if new_jobs else job

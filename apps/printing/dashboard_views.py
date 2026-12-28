from __future__ import annotations

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.audit import record_audit
from apps.printing.models import PrintAgentDevice, Printer, PrintJob
from apps.printing.services import (
    register_or_issue_agent_credentials,
    staff_verify_and_retry_job,
    transition_print_job,
)
from apps.shops.permissions import get_active_shop_and_membership, shop_staff_required


@shop_staff_required("can_manage_printers")
def printers_dashboard_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_manage_printers")
    new_credentials = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "set_default_printer":
            printer_id = request.POST.get("printer_id")
            printer = get_object_or_404(Printer, id=printer_id, shop=shop)
            Printer.objects.filter(shop=shop).update(is_default=False)
            printer.is_default = True
            printer.save(update_fields=["is_default", "updated_at"])
            record_audit(action="printer.default_changed", shop=shop, actor=request.user, target_type="Printer", target_id=printer.id, request=request)
            messages.success(request, f"Default printer set to '{printer.name}'.")
            return redirect("dashboard:printers")
        elif action == "issue_agent":
            device_name = (request.POST.get("device_name") or "Shop Print PC").strip()
            device, raw_token = register_or_issue_agent_credentials(
                shop=shop,
                device_name=device_name,
                actor=request.user,
                request=request,
            )
            new_credentials = {"device_identifier": device.device_identifier, "device_token": raw_token, "device_name": device.device_name}
            messages.success(request, f"Issued credentials for agent '{device.device_name}'. Copy the token now; it is shown only once.")

    printers = list(Printer.objects.filter(shop=shop).order_by("-is_default", "name"))
    agents = list(PrintAgentDevice.objects.filter(shop=shop).order_by("-last_heartbeat_at"))
    jobs = list(
        PrintJob.objects.filter(shop=shop)
        .select_related("order", "order_item", "printer", "agent_device")
        .order_by("-created_at")[:50]
    )
    return render(
        request,
        "dashboard/printers.html",
        {
            "shop": shop,
            "printers": printers,
            "agents": agents,
            "jobs": jobs,
            "new_credentials": new_credentials,
        },
    )


@shop_staff_required("can_manage_printers")
@require_POST
def print_job_action_view(request, job_id):
    shop, _ = get_active_shop_and_membership(request, "can_manage_printers")
    job = get_object_or_404(PrintJob, id=job_id, shop=shop)
    action = request.POST.get("action")

    if action == "pause" and job.status == PrintJob.Status.QUEUED:
        transition_print_job(job, new_status=PrintJob.Status.PAUSED, actor_label=f"staff:{request.user.username}", message="Paused by staff")
        messages.success(request, "Print job paused.")
    elif action == "resume" and job.status == PrintJob.Status.PAUSED:
        transition_print_job(job, new_status=PrintJob.Status.QUEUED, actor_label=f"staff:{request.user.username}", message="Resumed by staff")
        messages.success(request, "Print job resumed.")
    elif action == "cancel" and job.status in {PrintJob.Status.QUEUED, PrintJob.Status.PAUSED}:
        transition_print_job(job, new_status=PrintJob.Status.CANCELLED, actor_label=f"staff:{request.user.username}", message="Cancelled by staff")
        messages.success(request, "Print job cancelled.")
    elif action == "verify_printed":
        staff_verify_and_retry_job(job, staff_user=request.user, did_physical_print_succeed=True)
        messages.success(request, "Marked print job as physically completed.")
    elif action == "verify_failed_and_retry":
        staff_verify_and_retry_job(job, staff_user=request.user, did_physical_print_succeed=False)
        messages.success(request, "Verified physical print did not complete and queued a fresh retry job.")
    else:
        messages.warning(request, "Action not valid for the current print job state.")

    return redirect("dashboard:printers")


@shop_staff_required("can_manage_printers")
@require_POST
def agent_action_view(request, agent_id):
    shop, _ = get_active_shop_and_membership(request, "can_manage_printers")
    device = get_object_or_404(PrintAgentDevice, id=agent_id, shop=shop)
    action = request.POST.get("action")
    if action == "toggle_pause":
        device.is_paused = not device.is_paused
        device.save(update_fields=["is_paused", "updated_at"])
        messages.success(request, f"Agent '{device.device_name}' {'paused' if device.is_paused else 'resumed'}.")
    elif action == "revoke":
        device.is_active = False
        device.save(update_fields=["is_active", "updated_at"])
        messages.warning(request, f"Agent '{device.device_name}' deactivated.")
    return redirect("dashboard:printers")

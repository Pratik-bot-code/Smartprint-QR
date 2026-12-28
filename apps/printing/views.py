from __future__ import annotations

import mimetypes
from django.contrib.auth import authenticate
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.models import User
from apps.core.security import get_client_ip
from apps.documents.services import private_path_to_abs
from apps.orders.models import Order
from apps.orders.services import transition_order_status
from apps.payments.services import staff_confirm_offline_payment
from apps.printing.authentication import AuthenticatedAgentPrincipal, PrintAgentTokenAuthentication
from apps.printing.models import PrintAgentDevice, Printer, PrintJob
from apps.printing.services import (
    PrintWorkflowError,
    claim_next_queued_jobs,
    queue_print_jobs_for_order,
    register_or_issue_agent_credentials,
    rotate_agent_token,
    transition_print_job,
)
from apps.shops.models import ShopStaff


class AgentThrottle(ScopedRateThrottle):
    scope = "agent"


def _require_agent(request) -> PrintAgentDevice:
    if isinstance(request.user, AuthenticatedAgentPrincipal):
        return request.user.device
    raise PermissionError("Agent token authentication required.")


@api_view(["POST"])
@permission_classes([AllowAny])
def desktop_login_api(request):
    """Authenticate a shop staff user from SmartPrint QR Desktop and issue a device token."""
    username = (request.data.get("username") or "").strip()
    password = request.data.get("password") or ""
    shop_id = request.data.get("shop_id")
    device_name = (request.data.get("device_name") or "SmartPrint Desktop").strip()
    device_identifier = (request.data.get("device_identifier") or "").strip() or None

    user = authenticate(request, username=username, password=password)
    if user is None and "@" in username:
        matched = User.objects.filter(email__iexact=username).first()
        if matched:
            user = authenticate(request, username=matched.username, password=password)
    if user is None:
        return Response({"error": "Invalid username or password."}, status=status.HTTP_401_UNAUTHORIZED)

    memberships = list(
        ShopStaff.objects.select_related("shop")
        .filter(user=user, is_active=True, shop__is_active=True)
        .order_by("shop__name")
    )
    if not memberships:
        return Response({"error": "No active printing shop associated with this account."}, status=status.HTTP_403_FORBIDDEN)

    chosen = memberships[0]
    if shop_id:
        for m in memberships:
            if str(m.shop_id) == str(shop_id):
                chosen = m
                break

    device, raw_token = register_or_issue_agent_credentials(
        shop=chosen.shop,
        device_name=device_name,
        device_identifier=device_identifier,
        actor=user,
        request=request,
    )
    return Response(
        {
            "user": {"username": user.username, "email": user.email},
            "shops": [{"id": str(m.shop_id), "name": m.shop.name, "slug": m.shop.slug, "role": m.role} for m in memberships],
            "active_shop": {"id": str(chosen.shop_id), "name": chosen.shop.name, "slug": chosen.shop.slug},
            "device_identifier": device.device_identifier,
            "device_token": raw_token,
        }
    )


@api_view(["POST"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([AgentThrottle])
def agent_heartbeat_api(request):
    device = _require_agent(request)
    device.last_heartbeat_at = timezone.now()
    device.last_ip = get_client_ip(request)
    if request.data.get("agent_version"):
        device.agent_version = str(request.data["agent_version"])[:40]
    device.save(update_fields=["last_heartbeat_at", "last_ip", "agent_version", "updated_at"])

    discovered = request.data.get("printers") or []
    seen_names: list[str] = []
    for p in discovered:
        name = (p.get("name") or "").strip()[:150]
        if not name:
            continue
        seen_names.append(name)
        Printer.objects.update_or_create(
            shop=device.shop,
            name=name,
            defaults={
                "driver_name": (p.get("driver_name") or "")[:150],
                "port_name": (p.get("port_name") or "")[:100],
                "is_online": bool(p.get("is_online", True)),
                "status_message": (p.get("status_message") or "Ready")[:200],
                "supports_color": bool(p.get("supports_color", True)),
                "supports_duplex": bool(p.get("supports_duplex", False)),
                "supported_paper_sizes": p.get("supported_paper_sizes") or ["A4"],
                "last_seen_at": timezone.now(),
            },
        )

    if seen_names:
        # Mark printers not seen on this heartbeat as offline if previously synced
        Printer.objects.filter(shop=device.shop).exclude(name__in=seen_names).update(
            is_online=False, status_message="Not reported by agent"
        )
        if not Printer.objects.filter(shop=device.shop, is_default=True).exists():
            first_p = Printer.objects.filter(shop=device.shop).first()
            if first_p:
                first_p.is_default = True
                first_p.save(update_fields=["is_default", "updated_at"])

    return Response(
        {
            "shop_id": str(device.shop_id),
            "shop_name": device.shop.name,
            "is_paused": device.is_paused,
            "server_time": timezone.now().isoformat(),
        }
    )


@api_view(["POST"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def agent_rotate_token_api(request):
    device = _require_agent(request)
    new_token = rotate_agent_token(device, request=request)
    return Response({"device_identifier": device.device_identifier, "device_token": new_token})


@api_view(["GET"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([AgentThrottle])
def agent_claim_jobs_api(request):
    device = _require_agent(request)
    limit = min(10, max(1, int(request.GET.get("limit", 5))))
    jobs = claim_next_queued_jobs(device, limit=limit)
    payload = []
    for job in jobs:
        cfg = job.order_item.config
        doc = job.order_item.document
        payload.append(
            {
                "job_id": str(job.id),
                "idempotency_key": job.idempotency_key,
                "order_number": job.order.order_number,
                "customer_name": job.order.customer_name,
                "trigger_mode": job.trigger_mode,
                "printer_name": job.printer.name if job.printer else "",
                "document": {
                    "id": str(doc.id),
                    "filename": doc.original_filename,
                    "file_type": doc.file_type,
                    "page_count": doc.page_count,
                    "sha256_hash": doc.sha256_hash,
                    "download_path": f"/api/agent/jobs/{job.id}/document/",
                },
                "print_config": {
                    "paper_size": cfg.paper_size,
                    "paper_type": cfg.paper_type,
                    "color_mode": cfg.color_mode,
                    "duplex_mode": cfg.duplex_mode,
                    "orientation": cfg.orientation,
                    "copies": cfg.copies,
                    "resolved_pages": cfg.resolved_pages,
                    "pages_per_sheet": cfg.pages_per_sheet,
                },
            }
        )
    return Response({"is_paused": device.is_paused, "jobs": payload})


@api_view(["GET"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def agent_download_job_document_api(request, job_id):
    device = _require_agent(request)
    job = get_object_or_404(
        PrintJob.objects.select_related("order_item__document"),
        id=job_id,
        shop=device.shop,
    )
    if job.status not in {
        PrintJob.Status.ASSIGNED,
        PrintJob.Status.DOWNLOADED,
        PrintJob.Status.SUBMITTED_TO_SPOOLER,
        PrintJob.Status.SPOOLED,
    }:
        return Response({"error": "Job is not in an active printable state."}, status=status.HTTP_400_BAD_REQUEST)

    doc = job.order_item.document
    if doc.status == doc.Status.DELETED:
        raise Http404("Document deleted.")

    abs_path = private_path_to_abs(doc.effective_relative_path)
    if not abs_path.exists():
        raise Http404("Document file not found.")

    ctype, _ = mimetypes.guess_type(str(abs_path))
    resp = FileResponse(abs_path.open("rb"), content_type=ctype or "application/octet-stream")
    resp["Content-Disposition"] = f'attachment; filename="{doc.original_filename}"'
    return resp


@api_view(["POST"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def agent_update_job_status_api(request, job_id):
    device = _require_agent(request)
    job = get_object_or_404(PrintJob, id=job_id, shop=device.shop)
    new_status = (request.data.get("status") or "").strip()
    allowed = {
        PrintJob.Status.DOWNLOADED,
        PrintJob.Status.SUBMITTED_TO_SPOOLER,
        PrintJob.Status.SPOOLED,
        PrintJob.Status.COMPLETED,
        PrintJob.Status.NEEDS_VERIFICATION,
        PrintJob.Status.FAILED,
    }
    if new_status not in allowed:
        return Response({"error": f"Unsupported agent job status '{new_status}'."}, status=status.HTTP_400_BAD_REQUEST)

    transition_print_job(
        job,
        new_status=new_status,
        actor_label=f"agent:{device.device_identifier}",
        message=(request.data.get("message") or "")[:500],
        windows_spool_job_id=(request.data.get("windows_spool_job_id") or "")[:64],
        error_message=(request.data.get("error_message") or "")[:1000],
    )
    return Response({"job_id": str(job.id), "status": job.status})


@api_view(["GET"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def desktop_orders_feed_api(request):
    """Feed recent orders, items, print jobs, and printers to SmartPrint QR Desktop."""
    device = _require_agent(request)
    orders = list(
        Order.objects.filter(shop=device.shop)
        .select_related("payment")
        .prefetch_related("items__config", "items__document", "print_jobs__printer")
        .order_by("-created_at")[:50]
    )
    printers = list(Printer.objects.filter(shop=device.shop).order_by("-is_default", "name"))

    orders_data = []
    for o in orders:
        orders_data.append(
            {
                "id": str(o.id),
                "order_number": o.order_number,
                "customer_name": o.customer_name,
                "customer_phone": o.customer_phone,
                "status": o.status,
                "status_display": o.get_status_display(),
                "payment_method": o.payment_method,
                "payment_status": o.payment_status,
                "grand_total": str(o.grand_total),
                "total_physical_sheets": o.total_physical_sheets,
                "created_at": o.created_at.isoformat(),
                "items": [
                    {
                        "id": str(it.id),
                        "filename": it.document_name_snapshot,
                        "page_count": it.document_page_count,
                        "line_total": str(it.line_total),
                        "preview_path": f"/api/agent/desktop/orders/{o.id}/preview/{it.id}/",
                        "download_path": f"/api/agent/desktop/orders/{o.id}/file/{it.id}/",
                        "config": {
                            "paper_size": it.config.paper_size,
                            "paper_type": it.config.paper_type,
                            "color_mode": it.config.color_mode,
                            "duplex_mode": it.config.duplex_mode,
                            "orientation": it.config.orientation,
                            "copies": it.config.copies,
                            "resolved_pages": it.config.resolved_pages,
                            "pages_per_sheet": it.config.pages_per_sheet,
                        },
                    }
                    for it in o.items.all()
                ],
                "print_jobs": [
                    {
                        "id": str(j.id),
                        "status": j.status,
                        "trigger_mode": j.trigger_mode,
                        "printer_name": j.printer.name if j.printer else "",
                        "outcome_verified_by_staff": j.outcome_verified_by_staff,
                        "error_message": j.error_message,
                    }
                    for j in o.print_jobs.all()
                ],
            }
        )

    return Response(
        {
            "shop": {"id": str(device.shop_id), "name": device.shop.name},
            "is_paused": device.is_paused,
            "printers": [
                {
                    "id": str(p.id),
                    "name": p.name,
                    "is_default": p.is_default,
                    "is_online": p.is_online,
                    "supports_color": p.supports_color,
                    "supports_duplex": p.supports_duplex,
                    "status_message": p.status_message,
                }
                for p in printers
            ],
            "orders": orders_data,
        }
    )


@api_view(["POST"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def desktop_order_action_api(request, order_id):
    """Allow authenticated SmartPrint QR Desktop to accept, confirm cash, complete, or trigger print."""
    device = _require_agent(request)
    order = get_object_or_404(Order.objects.select_related("payment"), id=order_id, shop=device.shop)
    action = request.data.get("action")
    staff_actor = device.shop.owner  # Desktop session acts under shop authority

    if action in {"accepted", "processing", "ready", "completed", "cancelled", "rejected"}:
        transition_order_status(order, new_status=action, staff_user=staff_actor, request=request)
    elif action == "confirm_payment":
        staff_confirm_offline_payment(order, staff_user=staff_actor, note="Confirmed via Desktop App", request=request)
    elif action == "queue_print":
        if order.status == Order.Status.PENDING:
            transition_order_status(order, new_status=Order.Status.ACCEPTED, staff_user=staff_actor, request=request)
        printer_name = request.data.get("printer_name")
        printer = Printer.objects.filter(shop=device.shop, name=printer_name).first() if printer_name else None
        try:
            queue_print_jobs_for_order(
                order,
                trigger_mode=PrintJob.TriggerMode.MANUAL,
                printer=printer,
                actor_label=f"desktop:{device.device_identifier}",
            )
        except PrintWorkflowError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    else:
        return Response({"error": "Invalid desktop order action."}, status=status.HTTP_400_BAD_REQUEST)

    order.refresh_from_db()
    return Response({"order_number": order.order_number, "status": order.status, "payment_status": order.payment_status})


@api_view(["GET"])
@authentication_classes([PrintAgentTokenAuthentication])
@permission_classes([IsAuthenticated])
def desktop_order_item_file_api(request, order_id, item_id, mode="preview"):
    device = _require_agent(request)
    order = get_object_or_404(Order, id=order_id, shop=device.shop)
    item = get_object_or_404(order.items.select_related("document"), id=item_id)
    doc = item.document
    if doc.status == doc.Status.DELETED:
        raise Http404("Document deleted.")
    rel = doc.preview_relative_path if (mode == "preview" and doc.preview_relative_path) else doc.effective_relative_path
    abs_path = private_path_to_abs(rel)
    if not abs_path.exists():
        raise Http404("File not found.")
    ctype, _ = mimetypes.guess_type(str(abs_path))
    return FileResponse(abs_path.open("rb"), content_type=ctype or "application/octet-stream")

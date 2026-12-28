from __future__ import annotations

import csv
from datetime import datetime, timedelta
from decimal import Decimal
import io

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from apps.core.models import AuditLog
from apps.documents.views import build_signed_doc_url
from apps.orders.models import Order, PrintConfiguration
from apps.orders.services import transition_order_status
from apps.payments.models import Payment
from apps.payments.services import (
    PaymentVerificationError,
    staff_confirm_offline_payment,
    staff_mark_refunded,
)
from apps.printing.models import PrintAgentDevice, Printer, PrintJob
from apps.printing.services import PrintWorkflowError, queue_print_jobs_for_order
from apps.shops.permissions import get_active_shop_and_membership, shop_staff_required


@shop_staff_required()
def dashboard_overview_view(request):
    shop, membership = get_active_shop_and_membership(request)
    now = timezone.localtime()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    orders_qs = Order.objects.filter(shop=shop)
    paid_filter = Q(payment_status=Order.PaymentStatus.PAID)
    upi_filter = paid_filter & Q(
        payment_method__in=[Order.PaymentMethod.UPI_GATEWAY, Order.PaymentMethod.STATIC_UPI_QR]
    )
    cash_filter = paid_filter & Q(payment_method=Order.PaymentMethod.CASH)
    unpaid_active_filter = Q(
        payment_status__in=[Order.PaymentStatus.UNPAID, Order.PaymentStatus.PENDING_VERIFICATION]
    ) & ~Q(status__in=[Order.Status.CANCELLED, Order.Status.REJECTED])

    metrics = orders_qs.aggregate(
        total=Count("id"),
        pending=Count("id", filter=Q(status=Order.Status.PENDING)),
        accepted=Count("id", filter=Q(status=Order.Status.ACCEPTED)),
        processing=Count("id", filter=Q(status=Order.Status.PROCESSING)),
        ready=Count("id", filter=Q(status=Order.Status.READY)),
        completed=Count("id", filter=Q(status=Order.Status.COMPLETED)),
        cancelled=Count("id", filter=Q(status__in=[Order.Status.CANCELLED, Order.Status.REJECTED])),
        daily_revenue=Sum("grand_total", filter=paid_filter & Q(created_at__gte=today_start)),
        monthly_revenue=Sum("grand_total", filter=paid_filter & Q(created_at__gte=month_start)),
        upi_paid=Sum("grand_total", filter=upi_filter),
        cash_paid=Sum("grand_total", filter=cash_filter),
        unpaid_count=Count("id", filter=unpaid_active_filter),
    )

    counts = {
        k: metrics[k]
        for k in ("total", "pending", "accepted", "processing", "ready", "completed", "cancelled")
    }
    daily_revenue = metrics["daily_revenue"] or Decimal("0.00")
    monthly_revenue = metrics["monthly_revenue"] or Decimal("0.00")
    payment_summary = {
        "upi_paid": metrics["upi_paid"] or Decimal("0.00"),
        "cash_paid": metrics["cash_paid"] or Decimal("0.00"),
        "unpaid_count": metrics["unpaid_count"],
    }

    popular_configs = list(
        PrintConfiguration.objects.filter(order_item__order__shop=shop)
        .values("paper_size", "color_mode")
        .annotate(cnt=Count("id"))
        .order_by("-cnt")[:5]
    )

    printers = list(Printer.objects.filter(shop=shop).order_by("-is_default", "name"))
    agents = list(PrintAgentDevice.objects.filter(shop=shop))
    recent_orders = list(orders_qs.select_related("payment").order_by("-created_at")[:8])
    recent_activities = list(AuditLog.objects.filter(shop=shop).select_related("actor")[:10])
    needs_verification_jobs = PrintJob.objects.filter(
        shop=shop, status=PrintJob.Status.NEEDS_VERIFICATION
    ).count()

    return render(
        request,
        "dashboard/overview.html",
        {
            "shop": shop,
            "membership": membership,
            "counts": counts,
            "daily_revenue": daily_revenue,
            "monthly_revenue": monthly_revenue,
            "payment_summary": payment_summary,
            "popular_configs": popular_configs,
            "printers": printers,
            "agents": agents,
            "recent_orders": recent_orders,
            "recent_activities": recent_activities,
            "needs_verification_jobs": needs_verification_jobs,
        },
    )


@shop_staff_required("can_manage_orders")
def order_list_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_manage_orders")
    qs = Order.objects.filter(shop=shop).select_related("payment")

    q = (request.GET.get("q") or "").strip()
    status_filter = request.GET.get("status") or ""
    pay_filter = request.GET.get("payment_status") or ""
    sort_by = request.GET.get("sort") or "-created_at"

    if q:
        qs = qs.filter(
            Q(order_number__icontains=q)
            | Q(customer_name__icontains=q)
            | Q(customer_phone__icontains=q)
            | Q(customer_email__icontains=q)
        )
    if status_filter:
        qs = qs.filter(status=status_filter)
    if pay_filter:
        qs = qs.filter(payment_status=pay_filter)

    allowed_sorts = {"-created_at", "created_at", "-grand_total", "grand_total", "status"}
    if sort_by not in allowed_sorts:
        sort_by = "-created_at"
    qs = qs.order_by(sort_by)

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "dashboard/orders_list.html",
        {
            "shop": shop,
            "page_obj": page_obj,
            "q": q,
            "status_filter": status_filter,
            "pay_filter": pay_filter,
            "sort_by": sort_by,
            "status_choices": Order.Status.choices,
            "payment_status_choices": Order.PaymentStatus.choices,
        },
    )


@shop_staff_required("can_manage_orders")
def order_detail_view(request, order_id):
    shop, membership = get_active_shop_and_membership(request, "can_manage_orders")
    order = get_object_or_404(
        Order.objects.select_related("payment", "accepted_by").prefetch_related(
            "items__document", "items__config", "status_history__changed_by", "print_jobs__printer", "payment__transactions"
        ),
        id=order_id,
        shop=shop,
    )

    items_with_urls = []
    for item in order.items.all():
        preview_url = ""
        download_url = ""
        if item.document.status != item.document.Status.DELETED:
            preview_url = build_signed_doc_url(request, item.document, variant="preview")
            download_url = build_signed_doc_url(request, item.document, variant="effective")
        items_with_urls.append(
            {
                "item": item,
                "preview_url": preview_url,
                "download_url": download_url,
            }
        )

    printers = list(Printer.objects.filter(shop=shop).order_by("-is_default", "name"))
    return render(
        request,
        "dashboard/order_detail.html",
        {
            "shop": shop,
            "membership": membership,
            "order": order,
            "items_with_urls": items_with_urls,
            "printers": printers,
        },
    )


@shop_staff_required("can_manage_orders")
@require_POST
def order_action_view(request, order_id):
    shop, membership = get_active_shop_and_membership(request, "can_manage_orders")
    order = get_object_or_404(Order.objects.select_related("payment"), id=order_id, shop=shop)
    action = request.POST.get("action")

    if action in {"accepted", "processing", "ready", "completed", "cancelled", "rejected"}:
        reason = (request.POST.get("reason") or "").strip()
        transition_order_status(
            order,
            new_status=action,
            staff_user=request.user,
            rejection_reason=reason,
            note=reason,
            request=request,
        )
        messages.success(request, f"Order {order.order_number} marked as {order.get_status_display()}.")
    elif action == "confirm_payment":
        if not membership.can_confirm_cash:
            messages.error(request, "You do not have permission to confirm cash/manual UPI payments.")
        else:
            staff_confirm_offline_payment(order, staff_user=request.user, request=request)
            messages.success(request, f"Payment confirmed for {order.order_number}.")
    elif action == "refund":
        if not membership.can_confirm_cash:
            messages.error(request, "You do not have permission to issue refunds.")
        else:
            try:
                staff_mark_refunded(order, staff_user=request.user, note="Dashboard staff refund", request=request)
                messages.success(request, f"Refund recorded for {order.order_number}.")
            except PaymentVerificationError as exc:
                messages.error(request, str(exc))
    elif action == "queue_manual_print":
        if order.status == Order.Status.PENDING:
            transition_order_status(
                order,
                new_status=Order.Status.ACCEPTED,
                staff_user=request.user,
                note="Accepted for manual print",
                request=request,
            )
        printer_id = request.POST.get("printer_id")
        chosen_printer = Printer.objects.filter(id=printer_id, shop=shop).first() if printer_id else None
        try:
            jobs = queue_print_jobs_for_order(
                order,
                trigger_mode=PrintJob.TriggerMode.MANUAL,
                printer=chosen_printer,
                actor_label=f"staff:{request.user.username}",
            )
            if jobs:
                messages.success(request, f"Queued {len(jobs)} print job(s) for Windows Print Agent.")
            else:
                messages.info(request, "All items already have active, spooled, or completed print jobs.")
        except PrintWorkflowError as exc:
            messages.error(request, str(exc))

    return redirect("dashboard:order_detail", order_id=order.id)


def _resolve_report_range(request):
    preset = request.GET.get("range") or "monthly"
    now = timezone.localtime()
    if preset == "daily":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = now
    elif preset == "weekly":
        start = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = now
    elif preset == "custom":
        start_str = request.GET.get("start_date") or ""
        end_str = request.GET.get("end_date") or ""
        try:
            start = timezone.make_aware(datetime.strptime(start_str, "%Y-%m-%d"))
            end = timezone.make_aware(datetime.strptime(end_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
        except ValueError:
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            end = now
    else:
        preset = "monthly"
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = now
    return preset, start, end


@shop_staff_required("can_view_reports")
def sales_reports_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_view_reports")
    preset, start, end = _resolve_report_range(request)

    orders_qs = (
        Order.objects.filter(shop=shop, created_at__gte=start, created_at__lte=end)
        .select_related("payment")
        .order_by("-created_at")
    )
    paid_q = Q(payment_status=Order.PaymentStatus.PAID)
    summary = orders_qs.aggregate(
        total_orders=Count("id"),
        paid_count=Count("id", filter=paid_q),
        total_revenue=Sum("grand_total", filter=paid_q),
        upi_revenue=Sum(
            "grand_total",
            filter=paid_q & Q(payment_method__in=[Order.PaymentMethod.UPI_GATEWAY, Order.PaymentMethod.STATIC_UPI_QR]),
        ),
        cash_revenue=Sum("grand_total", filter=paid_q & Q(payment_method=Order.PaymentMethod.CASH)),
        total_sheets=Sum("total_physical_sheets"),
    )
    total_orders = summary["total_orders"] or 0
    paid_count = summary["paid_count"] or 0
    total_revenue = summary["total_revenue"] or Decimal("0.00")
    upi_revenue = summary["upi_revenue"] or Decimal("0.00")
    cash_revenue = summary["cash_revenue"] or Decimal("0.00")
    total_sheets = summary["total_sheets"] or 0

    export_fmt = request.GET.get("export")
    if export_fmt == "csv":
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="smartprint_{shop.slug}_{preset}_report.csv"'
        writer = csv.writer(resp)
        writer.writerow(["Order Number", "Date", "Customer", "Status", "Payment Method", "Payment Status", "Sheets", "Total (INR)"])
        for o in orders_qs.iterator(chunk_size=200):
            writer.writerow([
                o.order_number,
                timezone.localtime(o.created_at).strftime("%Y-%m-%d %H:%M"),
                o.customer_name,
                o.get_status_display(),
                o.get_payment_method_display(),
                o.get_payment_status_display(),
                o.total_physical_sheets,
                str(o.grand_total),
            ])
        return resp

    if export_fmt == "pdf":
        orders_pdf = list(orders_qs[:200])
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        w, h = A4
        c.setFillColor(colors.HexColor("#0F2744"))
        c.setFont("Helvetica-Bold", 18)
        c.drawString(20 * mm, h - 22 * mm, f"SmartPrint QR - Sales Report ({shop.name})")
        c.setFont("Helvetica", 10)
        c.setFillColor(colors.HexColor("#475569"))
        c.drawString(20 * mm, h - 29 * mm, f"Period: {start:%Y-%m-%d} to {end:%Y-%m-%d} ({preset.title()})")
        c.setFillColor(colors.black)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(20 * mm, h - 40 * mm, f"Paid Revenue: INR {total_revenue}  |  UPI: INR {upi_revenue}  |  Cash: INR {cash_revenue}  |  Orders: {total_orders}")

        y = h - 54 * mm
        c.setFont("Helvetica-Bold", 9)
        c.drawString(20 * mm, y, "Order #")
        c.drawString(58 * mm, y, "Customer")
        c.drawString(102 * mm, y, "Method")
        c.drawString(135 * mm, y, "Pay Status")
        c.drawString(170 * mm, y, "Amount")
        y -= 6 * mm
        c.setFont("Helvetica", 9)
        for o in orders_pdf:
            if y < 20 * mm:
                c.showPage()
                y = h - 20 * mm
            c.drawString(20 * mm, y, o.order_number)
            c.drawString(58 * mm, y, o.customer_name[:20])
            c.drawString(102 * mm, y, o.payment_method[:14])
            c.drawString(135 * mm, y, o.payment_status[:16])
            c.drawString(170 * mm, y, f"INR {o.grand_total}")
            y -= 5.5 * mm
        c.showPage()
        c.save()
        resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="smartprint_{shop.slug}_{preset}_report.pdf"'
        return resp

    return render(
        request,
        "dashboard/reports.html",
        {
            "shop": shop,
            "preset": preset,
            "start_date": start.strftime("%Y-%m-%d"),
            "end_date": end.strftime("%Y-%m-%d"),
            "orders": list(orders_qs[:100]),
            "total_orders": total_orders,
            "paid_count": paid_count,
            "total_revenue": total_revenue,
            "upi_revenue": upi_revenue,
            "cash_revenue": cash_revenue,
            "total_sheets": total_sheets,
        },
    )


@shop_staff_required("can_view_reports")
def audit_logs_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_view_reports")
    logs_qs = AuditLog.objects.filter(shop=shop).select_related("actor")
    paginator = Paginator(logs_qs, 40)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "dashboard/audit_logs.html", {"shop": shop, "page_obj": page_obj})


@shop_staff_required("can_manage_orders")
def customers_list_view(request):
    """Per-shop customer directory aggregated from customer print orders."""
    shop, _ = get_active_shop_and_membership(request, "can_manage_orders")
    q = (request.GET.get("q") or "").strip()
    qs = Order.objects.filter(shop=shop)
    if q:
        qs = qs.filter(
            Q(customer_name__icontains=q)
            | Q(customer_phone__icontains=q)
            | Q(customer_email__icontains=q)
        )

    customers_qs = (
        qs.values("customer_name", "customer_phone", "customer_email")
        .annotate(
            orders_count=Count("id"),
            total_sheets=Sum("total_physical_sheets"),
            total_spent=Sum("grand_total", filter=Q(payment_status=Order.PaymentStatus.PAID)),
            last_order_at=Max("created_at"),
        )
        .order_by("-last_order_at")
    )
    paginator = Paginator(customers_qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "dashboard/customers.html",
        {"shop": shop, "page_obj": page_obj, "q": q},
    )


@shop_staff_required("can_view_reports")
def payments_history_view(request):
    """Per-shop payment history and transaction ledger."""
    shop, _ = get_active_shop_and_membership(request, "can_view_reports")
    qs = (
        Payment.objects.filter(shop=shop)
        .select_related("order", "confirmed_by")
        .prefetch_related("transactions")
        .order_by("-created_at")
    )
    q = (request.GET.get("q") or "").strip()
    method_filter = request.GET.get("method") or ""
    status_filter = request.GET.get("status") or ""
    if q:
        qs = qs.filter(
            Q(order__order_number__icontains=q)
            | Q(order__customer_name__icontains=q)
            | Q(gateway_payment_id__icontains=q)
            | Q(manual_upi_reference__icontains=q)
        )
    if method_filter:
        qs = qs.filter(method=method_filter)
    if status_filter:
        qs = qs.filter(status=status_filter)

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "dashboard/payments.html",
        {
            "shop": shop,
            "page_obj": page_obj,
            "q": q,
            "method_filter": method_filter,
            "status_filter": status_filter,
            "method_choices": Payment.Method.choices,
            "status_choices": Payment.Status.choices,
        },
    )

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.core.audit import record_audit
from apps.core.models import AuditLog
from apps.documents.models import UploadedDocument
from apps.notifications.models import NotificationTemplate
from apps.notifications.services import dispatch_order_notification
from apps.orders.models import Order, OrderItem, OrderStatusHistory, PrintConfiguration
from apps.payments.models import Payment
from apps.pricing.services import (
    ItemQuote,
    PricingCalculationError,
    calculate_item_quote,
    calculate_order_totals,
)
from apps.shops.models import Shop


class OrderCreationError(ValueError):
    """Raised when an order cannot be validated or submitted."""


@transaction.atomic
def create_customer_order(
    *,
    shop: Shop,
    customer_session_token: str,
    customer_name: str,
    customer_phone: str = "",
    customer_email: str = "",
    customer_notes: str = "",
    payment_method: str = Order.PaymentMethod.CASH,
    item_configs: list[dict],
    idempotency_key: str | None = None,
    request=None,
) -> Order:
    """
    Create a customer order atomically using server-validated documents and server-computed pricing.
    """
    if not shop.is_active or not shop.is_accepting_orders:
        raise OrderCreationError("This printing shop is currently not accepting new orders.")

    if idempotency_key:
        existing = Order.objects.filter(shop=shop, idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing

    # Validate payment method against shop settings
    shop_settings = getattr(shop, "settings", None)
    if payment_method == Order.PaymentMethod.CASH and shop_settings and not shop_settings.allow_cash_payment:
        raise OrderCreationError("Cash payment is disabled for this shop.")
    if payment_method == Order.PaymentMethod.UPI_GATEWAY and shop_settings and not shop_settings.allow_upi_gateway:
        raise OrderCreationError("UPI Gateway payment is disabled for this shop.")
    if payment_method == Order.PaymentMethod.STATIC_UPI_QR and shop_settings and not shop_settings.allow_static_upi_qr:
        raise OrderCreationError("Manual Shop UPI QR is disabled for this shop.")
    if payment_method not in {
        Order.PaymentMethod.CASH,
        Order.PaymentMethod.UPI_GATEWAY,
        Order.PaymentMethod.STATIC_UPI_QR,
    }:
        raise OrderCreationError("Invalid payment method selected.")

    if not item_configs:
        raise OrderCreationError("Please upload and configure at least one document.")

    cleaned_name = (customer_name or "").strip()
    if not cleaned_name:
        raise OrderCreationError("Please enter your name for order pickup.")

    quoted_pairs: list[tuple[UploadedDocument, dict, ItemQuote]] = []
    for cfg in item_configs:
        doc_id = cfg.get("document_id")
        doc = UploadedDocument.objects.select_for_update().filter(
            id=doc_id,
            shop=shop,
            customer_session_token=customer_session_token,
        ).exclude(status__in=[UploadedDocument.Status.DELETED, UploadedDocument.Status.CORRUPT]).first()
        if doc is None:
            raise OrderCreationError("One or more uploaded documents could not be found or belong to another session.")

        try:
            quote = calculate_item_quote(
                shop=shop,
                document_page_count=doc.page_count,
                paper_size=cfg.get("paper_size", "A4"),
                paper_type=cfg.get("paper_type", "standard"),
                color_mode=cfg.get("color_mode", "bw"),
                duplex_mode=cfg.get("duplex_mode", "single"),
                orientation=cfg.get("orientation", "portrait"),
                copies=cfg.get("copies", 1),
                page_selection_mode=cfg.get("page_selection_mode", "all"),
                page_range_text=cfg.get("page_range_text", ""),
                pages_per_sheet=cfg.get("pages_per_sheet", 1),
                extra_service_codes=cfg.get("extra_services", []),
            )
        except PricingCalculationError as exc:
            raise OrderCreationError(f"{doc.original_filename}: {exc}") from exc
        quoted_pairs.append((doc, cfg, quote))

    totals = calculate_order_totals(shop, [q for _, _, q in quoted_pairs])

    initial_payment_status = (
        Order.PaymentStatus.PENDING_VERIFICATION
        if payment_method == Order.PaymentMethod.STATIC_UPI_QR
        else Order.PaymentStatus.UNPAID
    )

    order = Order.objects.create(
        shop=shop,
        customer_session_token=customer_session_token,
        idempotency_key=idempotency_key,
        customer_name=cleaned_name[:120],
        customer_phone=(customer_phone or "").strip()[:20],
        customer_email=(customer_email or "").strip()[:254],
        customer_notes=(customer_notes or "").strip()[:1000],
        status=Order.Status.PENDING,
        payment_method=payment_method,
        payment_status=initial_payment_status,
        items_subtotal=totals["items_subtotal"],
        discount_amount=totals["discount_amount"],
        minimum_order_adjustment=totals["minimum_order_adjustment"],
        tax_amount=totals["tax_amount"],
        grand_total=totals["grand_total"],
        total_physical_sheets=totals["total_physical_sheets"],
        total_printed_sides=totals["total_printed_sides"],
        price_snapshot=totals["price_snapshot"],
    )

    for doc, cfg, quote in quoted_pairs:
        item = OrderItem.objects.create(
            order=order,
            document=doc,
            document_name_snapshot=doc.original_filename,
            document_page_count=doc.page_count,
            print_subtotal=quote.print_subtotal,
            extras_subtotal=quote.extras_subtotal,
            line_total=quote.line_total,
            extra_services_snapshot=quote.extra_breakdown,
            pricing_rule_snapshot=quote.rule_snapshot,
        )
        PrintConfiguration.objects.create(
            order_item=item,
            paper_size=cfg.get("paper_size", "A4"),
            paper_type=cfg.get("paper_type", "standard"),
            color_mode=cfg.get("color_mode", "bw"),
            duplex_mode=cfg.get("duplex_mode", "single"),
            orientation=cfg.get("orientation", "portrait"),
            copies=quote.copies,
            page_selection_mode=cfg.get("page_selection_mode", "all"),
            page_range_text=cfg.get("page_range_text", ""),
            resolved_pages=quote.selected_pages,
            pages_per_sheet=quote.pages_per_sheet,
            printed_sides_per_copy=quote.printed_sides_per_copy,
            physical_sheets_per_copy=quote.physical_sheets_per_copy,
            total_printed_sides=quote.total_printed_sides,
            total_physical_sheets=quote.total_physical_sheets,
        )
        doc.status = UploadedDocument.Status.ATTACHED
        doc.save(update_fields=["status", "updated_at"])

    OrderStatusHistory.objects.create(
        order=order,
        from_status="",
        to_status=Order.Status.PENDING,
        note="Order submitted by customer",
    )

    Payment.objects.create(
        shop=shop,
        order=order,
        method=payment_method,
        provider=(
            "cash_counter"
            if payment_method == Order.PaymentMethod.CASH
            else ("manual_upi_qr" if payment_method == Order.PaymentMethod.STATIC_UPI_QR else "razorpay")
        ),
        status=(
            Payment.Status.PENDING_VERIFICATION
            if payment_method == Order.PaymentMethod.STATIC_UPI_QR
            else Payment.Status.CREATED
        ),
        amount=order.grand_total,
        currency=totals["price_snapshot"].get("currency", "INR"),
    )

    # Increment subscription usage counter
    sub = getattr(shop, "subscription", None)
    if sub is not None:
        sub.orders_used_this_period += 1
        sub.save(update_fields=["orders_used_this_period", "updated_at"])

    record_audit(
        action="order.submitted",
        shop=shop,
        actor_type=AuditLog.ActorType.CUSTOMER,
        target_type="Order",
        target_id=order.id,
        request=request,
        metadata={"order_number": order.order_number, "grand_total": str(order.grand_total), "payment_method": payment_method},
    )
    dispatch_order_notification(order, NotificationTemplate.EventKey.ORDER_SUBMITTED)
    return order


@transaction.atomic
def transition_order_status(
    order: Order,
    *,
    new_status: str,
    staff_user,
    note: str = "",
    rejection_reason: str = "",
    request=None,
) -> Order:
    """Safely advance order status with timestamps, history, notifications, and audit logs."""
    old_status = order.status
    if old_status == new_status:
        return order

    now = timezone.now()
    order.status = new_status
    if new_status == Order.Status.ACCEPTED:
        order.accepted_at = now
        order.accepted_by = staff_user
    elif new_status == Order.Status.PROCESSING:
        order.processing_at = now
    elif new_status == Order.Status.READY:
        order.ready_at = now
    elif new_status == Order.Status.COMPLETED:
        order.completed_at = now
    elif new_status == Order.Status.CANCELLED:
        order.cancelled_at = now
    elif new_status == Order.Status.REJECTED:
        order.rejection_reason = (rejection_reason or note)[:255]

    order.save()
    OrderStatusHistory.objects.create(
        order=order,
        from_status=old_status,
        to_status=new_status,
        changed_by=staff_user,
        note=note or rejection_reason,
    )
    record_audit(
        action=f"order.{new_status}",
        shop=order.shop,
        actor=staff_user,
        target_type="Order",
        target_id=order.id,
        request=request,
        metadata={"order_number": order.order_number, "from": old_status, "to": new_status},
    )

    event_map = {
        Order.Status.ACCEPTED: NotificationTemplate.EventKey.ORDER_ACCEPTED,
        Order.Status.PROCESSING: NotificationTemplate.EventKey.ORDER_PROCESSING,
        Order.Status.READY: NotificationTemplate.EventKey.ORDER_READY,
        Order.Status.COMPLETED: NotificationTemplate.EventKey.ORDER_COMPLETED,
    }
    if new_status in event_map:
        dispatch_order_notification(order, event_map[new_status])

    return order

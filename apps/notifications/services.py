from __future__ import annotations

import logging
from django.conf import settings
from django.core.mail import send_mail
import requests

from apps.notifications.models import NotificationLog, NotificationTemplate
from apps.shops.models import Shop

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATES = [
    (
        NotificationTemplate.EventKey.ORDER_SUBMITTED,
        "Order {order_number} received at {shop_name}",
        "Hi {customer_name}, your print order {order_number} (INR {grand_total}) has been submitted to {shop_name}. Track status: {tracking_url}",
    ),
    (
        NotificationTemplate.EventKey.ORDER_ACCEPTED,
        "Order {order_number} accepted - {shop_name}",
        "Hi {customer_name}, {shop_name} has accepted your order {order_number}.",
    ),
    (
        NotificationTemplate.EventKey.ORDER_PROCESSING,
        "Your documents are being printed ({order_number})",
        "Hi {customer_name}, {shop_name} is currently printing order {order_number}.",
    ),
    (
        NotificationTemplate.EventKey.ORDER_READY,
        "Order {order_number} is Ready for Collection!",
        "Hi {customer_name}, your print order {order_number} is ready at {shop_name}. Please collect it at the counter.",
    ),
    (
        NotificationTemplate.EventKey.ORDER_COMPLETED,
        "Order {order_number} completed - Thank you!",
        "Hi {customer_name}, thank you for printing with {shop_name} (Order {order_number}).",
    ),
    (
        NotificationTemplate.EventKey.PAYMENT_CONFIRMED,
        "Payment confirmed for {order_number}",
        "Hi {customer_name}, payment of INR {grand_total} for order {order_number} has been verified at {shop_name}.",
    ),
]


def ensure_default_templates_for_shop(shop: Shop) -> None:
    for key, subj, body in DEFAULT_TEMPLATES:
        NotificationTemplate.objects.get_or_create(
            shop=shop,
            event_key=key,
            defaults={"subject_template": subj, "body_template": body, "is_enabled": True},
        )


def dispatch_order_notification(order, event_key: str) -> None:
    """
    Create in-app notification and optionally send Email / WhatsApp Business Cloud API
    without ever exposing private document paths or links.
    """
    shop = order.shop
    shop_settings = getattr(shop, "settings", None)
    template = NotificationTemplate.objects.filter(shop=shop, event_key=event_key, is_enabled=True).first()
    if template is None:
        return

    tracking_url = f"{settings.SITE_BASE_URL}/track/{order.order_number}/?token={order.tracking_token}"
    context = {
        "order_number": order.order_number,
        "shop_name": shop.name,
        "customer_name": order.customer_name or "Customer",
        "grand_total": str(order.grand_total),
        "tracking_url": tracking_url,
    }
    subject = template.subject_template.format(**context)
    body = template.body_template.format(**context)

    # Always record in-app notification for order tracking page
    NotificationLog.objects.create(
        shop=shop,
        order=order,
        channel=NotificationLog.Channel.IN_APP,
        recipient=order.order_number,
        event_key=event_key,
        subject=subject,
        message_body=body,
        status=NotificationLog.Status.SENT,
    )

    # Email notification if enabled and customer email exists
    if shop_settings and shop_settings.notify_customer_email and order.customer_email:
        log = NotificationLog.objects.create(
            shop=shop,
            order=order,
            channel=NotificationLog.Channel.EMAIL,
            recipient=order.customer_email,
            event_key=event_key,
            subject=subject,
            message_body=body,
            status=NotificationLog.Status.QUEUED,
        )
        try:
            send_mail(
                subject=subject,
                message=body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[order.customer_email],
                fail_silently=False,
            )
            log.status = NotificationLog.Status.SENT
            log.save(update_fields=["status", "updated_at"])
        except Exception as exc:
            logger.warning("Email send failed for %s: %s", order.order_number, exc)
            log.status = NotificationLog.Status.FAILED
            log.provider_response = str(exc)[:500]
            log.save(update_fields=["status", "provider_response", "updated_at"])

    # Optional WhatsApp Business Cloud API adapter
    if (
        settings.WHATSAPP_API_ENABLED
        and shop_settings
        and shop_settings.notify_customer_whatsapp
        and order.customer_phone
        and settings.WHATSAPP_PHONE_NUMBER_ID
        and settings.WHATSAPP_ACCESS_TOKEN
    ):
        wa_log = NotificationLog.objects.create(
            shop=shop,
            order=order,
            channel=NotificationLog.Channel.WHATSAPP,
            recipient=order.customer_phone,
            event_key=event_key,
            subject=subject,
            message_body=body,
            status=NotificationLog.Status.QUEUED,
        )
        try:
            url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": order.customer_phone,
                    "type": "text",
                    "text": {"body": body},
                },
                timeout=8,
            )
            wa_log.provider_response = f"HTTP {resp.status_code}: {resp.text[:300]}"
            wa_log.status = NotificationLog.Status.SENT if resp.ok else NotificationLog.Status.FAILED
            wa_log.save(update_fields=["status", "provider_response", "updated_at"])
        except Exception as exc:
            wa_log.status = NotificationLog.Status.FAILED
            wa_log.provider_response = str(exc)[:500]
            wa_log.save(update_fields=["status", "provider_response", "updated_at"])

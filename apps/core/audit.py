from __future__ import annotations

from typing import Any, Optional

from .models import AuditLog
from .security import get_client_ip


def record_audit(
    *,
    action: str,
    shop=None,
    actor=None,
    actor_type: str = AuditLog.ActorType.USER,
    target_type: str = "",
    target_id: Any = "",
    request=None,
    metadata: Optional[dict] = None,
) -> AuditLog:
    """Create an AuditLog entry safely."""
    ua = ""
    if request is not None:
        ua = (request.META.get("HTTP_USER_AGENT") or "")[:300]
    return AuditLog.objects.create(
        shop=shop,
        actor=actor if (actor is not None and getattr(actor, "is_authenticated", False)) else None,
        actor_type=actor_type,
        action=action[:120],
        target_type=str(target_type)[:80],
        target_id=str(target_id)[:80],
        ip_address=get_client_ip(request),
        user_agent=ua,
        metadata=metadata or {},
    )

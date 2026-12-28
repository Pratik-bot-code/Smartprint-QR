from __future__ import annotations

from dataclasses import dataclass
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from apps.core.security import verify_hashed_token
from apps.printing.models import PrintAgentDevice


@dataclass
class AuthenticatedAgentPrincipal:
    """DRF request.user principal for authenticated Windows Print Agent devices."""

    device: PrintAgentDevice
    is_authenticated: bool = True

    @property
    def pk(self) -> str:
        return str(self.device.id)

    @property
    def username(self) -> str:
        return f"agent:{self.device.device_identifier}"


class PrintAgentTokenAuthentication(BaseAuthentication):
    """
    Authenticate Print Agent / Desktop requests via headers:
      X-Agent-Id: <device_identifier>
      Authorization: Bearer <raw_device_token>
    """

    keyword = "Bearer"

    def authenticate(self, request):
        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        device_id = request.META.get("HTTP_X_AGENT_ID", "").strip()
        if not auth_header.startswith(f"{self.keyword} ") or not device_id:
            return None

        raw_token = auth_header[len(self.keyword) + 1 :].strip()
        if not raw_token:
            raise AuthenticationFailed("Empty agent bearer token.")

        device = PrintAgentDevice.objects.select_related("shop").filter(
            device_identifier=device_id,
            is_active=True,
            shop__is_active=True,
        ).first()
        if device is None:
            raise AuthenticationFailed("Unknown or inactive print agent device.")

        valid_current = verify_hashed_token(raw_token, device.token_hash)
        valid_previous = bool(device.previous_token_hash) and verify_hashed_token(
            raw_token, device.previous_token_hash
        )
        if not (valid_current or valid_previous):
            raise AuthenticationFailed("Invalid print agent credentials.")

        return (AuthenticatedAgentPrincipal(device=device), device)

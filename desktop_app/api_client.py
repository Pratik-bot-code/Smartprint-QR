"""HTTPS API client connecting SmartPrint QR Desktop to the cloud backend."""
from __future__ import annotations

import requests

from desktop_app.storage import DesktopConfig
from print_agent.windows_print import DiscoveredPrinter


class SmartPrintAPIError(RuntimeError):
    """Raised when the SmartPrint QR cloud API returns an error or is unreachable."""


class SmartPrintDesktopClient:
    def __init__(self, config: DesktopConfig):
        self.config = config
        self.session = requests.Session()

    def _url(self, path: str) -> str:
        return f"{self.config.server_url.rstrip('/')}{path}"

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "X-Agent-Id": self.config.device_identifier,
            "Authorization": f"Bearer {self.config.device_token}",
        }

    def login(self, server_url: str, username: str, password: str, shop_id: str | None = None) -> dict:
        self.config.server_url = server_url.rstrip("/")
        try:
            resp = self.session.post(
                self._url("/api/agent/login/"),
                json={
                    "username": username,
                    "password": password,
                    "shop_id": shop_id,
                    "device_name": self.config.device_name,
                    "device_identifier": self.config.device_identifier or None,
                },
                timeout=10,
            )
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Cannot reach server: {exc}") from exc

        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        if not resp.ok:
            raise SmartPrintAPIError(data.get("error") or f"Login failed ({resp.status_code})")

        self.config.username = data["user"]["username"]
        self.config.shops = data.get("shops", [])
        self.config.active_shop_id = data["active_shop"]["id"]
        self.config.active_shop_name = data["active_shop"]["name"]
        self.config.device_identifier = data["device_identifier"]
        self.config.device_token = data["device_token"]
        self.config.save()
        return data

    def send_heartbeat(self, printers: list[DiscoveredPrinter]) -> dict:
        try:
            resp = self.session.post(
                self._url("/api/agent/heartbeat/"),
                json={
                    "agent_version": "1.0.0-desktop",
                    "printers": [
                        {
                            "name": p.name,
                            "driver_name": p.driver_name,
                            "port_name": p.port_name,
                            "is_online": p.is_online,
                            "status_message": p.status_message,
                            "supports_color": p.supports_color,
                            "supports_duplex": p.supports_duplex,
                            "supported_paper_sizes": p.supported_paper_sizes,
                        }
                        for p in printers
                    ],
                },
                headers=self._headers,
                timeout=10,
            )
            if not resp.ok:
                raise SmartPrintAPIError(f"Heartbeat error ({resp.status_code})")
            return resp.json()
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Connection offline: {exc}") from exc

    def fetch_orders(self) -> dict:
        try:
            resp = self.session.get(self._url("/api/agent/desktop/orders/"), headers=self._headers, timeout=12)
            if not resp.ok:
                raise SmartPrintAPIError(f"Failed loading orders ({resp.status_code})")
            return resp.json()
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Connection offline: {exc}") from exc

    def order_action(self, order_id: str, action: str, printer_name: str = "") -> dict:
        try:
            resp = self.session.post(
                self._url(f"/api/agent/desktop/orders/{order_id}/action/"),
                json={"action": action, "printer_name": printer_name},
                headers=self._headers,
                timeout=12,
            )
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if not resp.ok:
                raise SmartPrintAPIError(data.get("error") or f"Action failed ({resp.status_code})")
            return data
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Connection offline: {exc}") from exc

    def fetch_bytes(self, relative_path: str) -> bytes:
        try:
            resp = self.session.get(self._url(relative_path), headers=self._headers, timeout=30)
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Failed fetching file: {exc}") from exc

    def rotate_token(self) -> str:
        try:
            resp = self.session.post(self._url("/api/agent/rotate-token/"), headers=self._headers, timeout=10)
            resp.raise_for_status()
            tok = resp.json()["device_token"]
            self.config.device_token = tok
            self.config.save()
            return tok
        except requests.RequestException as exc:
            raise SmartPrintAPIError(f"Token rotation failed: {exc}") from exc

"""Secure local configuration and logging for the SmartPrint QR Windows Print Agent."""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys


def get_app_data_dir() -> Path:
    candidates = []
    if os.getenv("SMARTPRINT_APPDATA_DIR"):
        candidates.append(Path(os.getenv("SMARTPRINT_APPDATA_DIR")))
    if os.getenv("LOCALAPPDATA"):
        candidates.append(Path(os.getenv("LOCALAPPDATA")) / "SmartPrintQR")
    candidates.append(Path.home() / ".smartprint_qr")
    import tempfile
    candidates.append(Path(tempfile.gettempdir()) / "SmartPrintQR")

    for d in candidates:
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return d
        except OSError:
            continue
    return Path.cwd()


def setup_agent_logging(name: str = "smartprint_agent") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s %(name)s: %(message)s")

    try:
        log_file = get_app_data_dir() / f"{name}.log"
        fh = RotatingFileHandler(log_file, maxBytes=3 * 1024 * 1024, backupCount=4, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def _protect_bytes(raw: bytes) -> bytes:
    if sys.platform == "win32":
        import win32crypt

        return win32crypt.CryptProtectData(raw, "SmartPrintQR", None, None, None, 0)
    return base64.b64encode(raw)


def _unprotect_bytes(blob: bytes) -> bytes:
    if sys.platform == "win32":
        import win32crypt

        _, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return raw
    return base64.b64decode(blob)


@dataclass
class AgentConfig:
    server_url: str = "http://127.0.0.1:8000"
    device_identifier: str = ""
    device_token: str = ""
    poll_interval_seconds: int = 5
    heartbeat_interval_seconds: int = 20
    auto_print_enabled: bool = True
    verify_ssl: bool = True

    @classmethod
    def config_path(cls) -> Path:
        return get_app_data_dir() / "agent_config.dat"

    def save(self) -> None:
        raw = json.dumps(asdict(self)).encode("utf-8")
        protected = _protect_bytes(raw)
        self.config_path().write_bytes(protected)

    @classmethod
    def load(cls) -> "AgentConfig":
        p = cls.config_path()
        if not p.exists():
            return cls()
        try:
            raw = _unprotect_bytes(p.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except Exception:
            return cls()

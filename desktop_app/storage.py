"""Local encrypted config & isolated SQLite offline job store for SmartPrint QR Desktop."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import sqlite3
import uuid

from print_agent.config import _protect_bytes, _unprotect_bytes, get_app_data_dir


@dataclass
class DesktopConfig:
    server_url: str = "http://127.0.0.1:8000"
    username: str = ""
    device_name: str = "SmartPrint Desktop PC"
    device_identifier: str = ""
    device_token: str = ""
    active_shop_id: str = ""
    active_shop_name: str = ""
    shops: list[dict] = field(default_factory=list)
    auto_print_enabled: bool = False
    poll_interval_seconds: int = 8

    @classmethod
    def path(cls) -> Path:
        return get_app_data_dir() / "desktop_config.dat"

    def save(self) -> None:
        raw = json.dumps(asdict(self)).encode("utf-8")
        self.path().write_bytes(_protect_bytes(raw))

    @classmethod
    def load(cls) -> "DesktopConfig":
        p = cls.path()
        if not p.exists():
            return cls()
        try:
            raw = _unprotect_bytes(p.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except Exception:
            return cls()


class OfflineJobStore:
    """
    SQLite store dedicated exclusively to local offline manual prints.
    Kept strictly separate from cloud orders.
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or (get_app_data_dir() / "offline_jobs.db")
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS offline_jobs (
                    id TEXT PRIMARY KEY,
                    file_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    printer_name TEXT NOT NULL,
                    paper_size TEXT NOT NULL,
                    color_mode TEXT NOT NULL,
                    copies INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    message TEXT NOT NULL DEFAULT '',
                    job_origin TEXT NOT NULL DEFAULT 'OFFLINE_LOCAL_ONLY',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                )
                """
            )

    def add_job(
        self,
        *,
        file_path: str,
        filename: str,
        printer_name: str,
        paper_size: str,
        color_mode: str,
        copies: int,
        status: str,
        message: str = "",
    ) -> str:
        job_id = str(uuid.uuid4())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_jobs (id, file_path, filename, printer_name, paper_size, color_mode, copies, status, message, job_origin)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OFFLINE_LOCAL_ONLY')
                """,
                (job_id, file_path, filename, printer_name, paper_size, color_mode, copies, status, message),
            )
        return job_id

    def list_jobs(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

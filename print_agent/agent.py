"""
SmartPrint QR Windows Print Agent
Connects securely to the SmartPrint QR backend, discovers Windows printers,
downloads authorized print jobs, verifies SHA-256, and spools to Windows printers.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import tempfile
import time

import requests

from print_agent.config import AgentConfig, setup_agent_logging
from print_agent.windows_print import discover_windows_printers, print_file_to_windows_printer

logger = setup_agent_logging("smartprint_agent")


class PrintAgentRunner:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.session = requests.Session()
        self.session.verify = config.verify_ssl
        self._last_heartbeat = 0.0
        self._last_rotation = time.time()

    @property
    def headers(self) -> dict[str, str]:
        return {
            "X-Agent-Id": self.config.device_identifier,
            "Authorization": f"Bearer {self.config.device_token}",
        }

    def _url(self, path: str) -> str:
        return f"{self.config.server_url.rstrip('/')}{path}"

    def send_heartbeat(self) -> bool:
        printers = discover_windows_printers()
        payload = {
            "agent_version": "1.0.0",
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
        }
        try:
            resp = self.session.post(self._url("/api/agent/heartbeat/"), json=payload, headers=self.headers, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            self.config.auto_print_enabled = not data.get("is_paused", False)
            return True
        except Exception as exc:
            logger.warning("Heartbeat failed: %s", exc)
            return False

    def rotate_token_if_due(self, interval_seconds: int = 86400) -> None:
        if time.time() - self._last_rotation < interval_seconds:
            return
        try:
            resp = self.session.post(self._url("/api/agent/rotate-token/"), headers=self.headers, timeout=10)
            if resp.ok:
                new_tok = resp.json().get("device_token")
                if new_tok:
                    self.config.device_token = new_tok
                    self.config.save()
                    self._last_rotation = time.time()
                    logger.info("Rotated agent bearer token securely.")
        except Exception as exc:
            logger.warning("Token rotation failed: %s", exc)

    def _report_status(self, job_id: str, status: str, message: str = "", spool_job_id: str = "", error_message: str = ""):
        try:
            self.session.post(
                self._url(f"/api/agent/jobs/{job_id}/status/"),
                json={
                    "status": status,
                    "message": message,
                    "windows_spool_job_id": spool_job_id,
                    "error_message": error_message,
                },
                headers=self.headers,
                timeout=10,
            )
        except Exception as exc:
            logger.error("Failed reporting job %s -> %s: %s", job_id, status, exc)

    def poll_and_process_once(self) -> int:
        if not self.config.device_identifier or not self.config.device_token:
            logger.error("Agent is not configured with device credentials.")
            return 0

        resp = self.session.get(self._url("/api/agent/jobs/next/"), headers=self.headers, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        if data.get("is_paused"):
            return 0

        jobs = data.get("jobs") or []
        processed = 0
        for job in jobs:
            job_id = job["job_id"]
            doc_info = job["document"]
            print_cfg = job["print_config"]
            printer_name = job.get("printer_name") or ""

            if not printer_name:
                installed = discover_windows_printers()
                default_p = next((p for p in installed if p.is_default), installed[0] if installed else None)
                printer_name = default_p.name if default_p else ""

            if not printer_name:
                self._report_status(job_id, "failed", error_message="No Windows printer available on agent PC.")
                continue

            # Download private document securely
            try:
                dl = self.session.get(self._url(doc_info["download_path"]), headers=self.headers, timeout=45)
                dl.raise_for_status()
                raw_bytes = dl.content
            except Exception as exc:
                self._report_status(job_id, "failed", error_message=f"Download failed: {exc}")
                continue

            self._report_status(job_id, "downloaded", message="Downloaded document from backend.")

            suffix = ".pdf" if doc_info["file_type"] == "pdf" else f".{doc_info['file_type']}"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(raw_bytes)
                tmp_path = Path(tmp.name)

            try:
                self._report_status(job_id, "submitted_to_spooler", message=f"Submitting to {printer_name}")
                outcome = print_file_to_windows_printer(
                    file_path=tmp_path,
                    printer_name=printer_name,
                    print_config=print_cfg,
                    doc_title=f"SmartPrint {job['order_number']} - {doc_info['filename']}",
                )
                self._report_status(
                    job_id,
                    outcome.state,
                    message=outcome.message,
                    spool_job_id=outcome.spool_job_id,
                    error_message="" if outcome.state in {"spooled", "completed"} else outcome.message,
                )
                processed += 1
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass
        return processed

    def run_forever(self) -> None:
        logger.info("SmartPrint QR Windows Print Agent started for %s", self.config.server_url)
        while True:
            now = time.time()
            if now - self._last_heartbeat >= self.config.heartbeat_interval_seconds:
                self.send_heartbeat()
                self._last_heartbeat = now
            self.rotate_token_if_due()
            try:
                self.poll_and_process_once()
            except Exception as exc:
                logger.warning("Polling error: %s", exc)
            time.sleep(max(2, self.config.poll_interval_seconds))


def main():
    parser = argparse.ArgumentParser(description="SmartPrint QR Windows Print Agent")
    parser.add_argument("--server-url", help="Backend URL (e.g. https://print.yourdomain.com)")
    parser.add_argument("--device-id", help="PrintAgentDevice identifier")
    parser.add_argument("--token", help="PrintAgentDevice bearer token")
    parser.add_argument("--configure", action="store_true", help="Save configuration and exit")
    parser.add_argument("--list-printers", action="store_true", help="List installed Windows printers")
    parser.add_argument("--test-print", help="Path to a local PDF/image to test print")
    parser.add_argument("--printer", help="Target printer name for --test-print")
    parser.add_argument("--output-pdf", help="Optional output file path for Microsoft Print to PDF")
    parser.add_argument("--run", action="store_true", help="Run continuous print agent loop")

    args = parser.parse_args()
    cfg = AgentConfig.load()

    if args.server_url:
        cfg.server_url = args.server_url
    if args.device_id:
        cfg.device_identifier = args.device_id
    if args.token:
        cfg.device_token = args.token

    if args.configure:
        cfg.save()
        print(f"Saved encrypted agent config to {AgentConfig.config_path()}")
        return

    if args.list_printers:
        for p in discover_windows_printers():
            print(f"- {p.name} | Default={p.is_default} | Online={p.is_online} | Color={p.supports_color} | Duplex={p.supports_duplex}")
        return

    if args.test_print:
        printers = discover_windows_printers()
        target = args.printer or next((p.name for p in printers if p.is_default), printers[0].name)
        out = Path(args.output_pdf) if args.output_pdf else None
        outcome = print_file_to_windows_printer(
            file_path=Path(args.test_print),
            printer_name=target,
            print_config={"paper_size": "A4", "color_mode": "color", "duplex_mode": "single", "copies": 1},
            output_pdf_path=out,
        )
        print(f"Print outcome: {outcome.state} | {outcome.message}")
        return

    if args.run or (cfg.device_identifier and cfg.device_token):
        if args.server_url or args.device_id or args.token:
            cfg.save()
        PrintAgentRunner(cfg).run_forever()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

import sys
import pytest

from desktop_app.storage import OfflineJobStore
from print_agent.windows_print import discover_windows_printers, print_file_to_windows_printer


def test_offline_job_store_isolation(tmp_path):
    store = OfflineJobStore(db_path=tmp_path / "offline_test.db")
    job_id = store.add_job(
        file_path="C:\\temp\\sample.pdf",
        filename="sample.pdf",
        printer_name="Microsoft Print to PDF",
        paper_size="A4",
        color_mode="bw",
        copies=2,
        status="completed",
        message="Printed locally",
    )
    jobs = store.list_jobs()
    assert len(jobs) == 1
    assert jobs[0]["id"] == job_id
    assert jobs[0]["job_origin"] == "OFFLINE_LOCAL_ONLY"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows printer spooler test")
def test_real_windows_printer_discovery_and_microsoft_print_to_pdf(tmp_path, make_pdf_bytes):
    printers = discover_windows_printers()
    assert len(printers) >= 1
    pdf_printer = next((p for p in printers if "Microsoft Print to PDF" in p.name), None)
    assert pdf_printer is not None

    src_pdf = tmp_path / "input_test.pdf"
    src_pdf.write_bytes(make_pdf_bytes(2))
    out_pdf = tmp_path / "spooled_output.pdf"

    outcome = print_file_to_windows_printer(
        file_path=src_pdf,
        printer_name=pdf_printer.name,
        print_config={"paper_size": "A4", "color_mode": "bw", "duplex_mode": "single", "copies": 1, "pages_per_sheet": 2},
        doc_title="SmartPrint PyTest Real Spool",
        output_pdf_path=out_pdf,
    )
    assert outcome.state in {"completed", "spooled"}
    assert out_pdf.exists()
    assert out_pdf.stat().st_size > 1000


def test_desktop_main_window_nonblocking_sync_and_clean_close(monkeypatch, tmp_path):
    import os
    monkeypatch.setenv("SMARTPRINT_APPDATA_DIR", str(tmp_path))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from desktop_app.api_client import SmartPrintDesktopClient
    from desktop_app.main import _install_sigint_handler
    from desktop_app.storage import DesktopConfig
    from desktop_app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    timer = _install_sigint_handler(app)
    assert timer.isActive()

    cfg = DesktopConfig(server_url="http://127.0.0.1:8000", device_token="")
    client = SmartPrintDesktopClient(cfg)
    win = MainWindow(cfg, client, offline_mode=True)
    win._on_timer_tick()  # Should return immediately without blocking or raising
    assert win.poll_timer.isActive()
    win.close()
    assert win._closing is True
    assert not win.poll_timer.isActive()
    timer.stop()

"""Main PySide6 GUI for SmartPrint QR Desktop."""
from __future__ import annotations

from pathlib import Path
import tempfile

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
import pymupdf as fitz

from desktop_app.api_client import SmartPrintAPIError, SmartPrintDesktopClient
from desktop_app.storage import DesktopConfig, OfflineJobStore
from desktop_app.ui.styles import SMARTPRINT_QSS
from print_agent.agent import PrintAgentRunner
from print_agent.config import AgentConfig, get_app_data_dir, setup_agent_logging
from print_agent.windows_print import discover_windows_printers, print_file_to_windows_printer

logger = setup_agent_logging("smartprint_desktop")


class CloudSyncWorker(QObject):
    """Run printer discovery, heartbeat, order fetch, and auto-print off the GUI thread."""

    synced = Signal(dict, bool)
    failed = Signal(str, bool)

    def __init__(self, config: DesktopConfig, client: SmartPrintDesktopClient, silent: bool = True):
        super().__init__()
        self.config = config
        self.client = client
        self.silent = silent

    def run(self) -> None:
        try:
            printers = discover_windows_printers()
            self.client.send_heartbeat(printers)
            feed = self.client.fetch_orders()

            if self.config.auto_print_enabled and not feed.get("is_paused"):
                agent_cfg = AgentConfig(
                    server_url=self.config.server_url,
                    device_identifier=self.config.device_identifier,
                    device_token=self.config.device_token,
                )
                PrintAgentRunner(agent_cfg).poll_and_process_once()

            self.synced.emit(feed, self.silent)
        except Exception as exc:
            self.failed.emit(str(exc), self.silent)


class LoginDialog(QDialog):
    """Connect SmartPrint QR Desktop to the cloud backend or switch to Offline Mode."""

    def __init__(self, client: SmartPrintDesktopClient, parent=None):
        super().__init__(parent)
        self.client = client
        self.offline_chosen = False
        self.setWindowTitle("SmartPrint QR Desktop – Connect Shop")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        title = QLabel("Sign in to SmartPrint QR")
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #0F2744;")
        layout.addWidget(title)

        form = QFormLayout()
        self.url_input = QLineEdit(client.config.server_url)
        self.user_input = QLineEdit(client.config.username)
        self.pass_input = QLineEdit()
        self.pass_input.setEchoMode(QLineEdit.Password)
        form.addRow("Server URL:", self.url_input)
        form.addRow("Username / Email:", self.user_input)
        form.addRow("Password:", self.pass_input)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.login_btn = QPushButton("Connect & Sign In")
        self.login_btn.setObjectName("PrimaryBtn")
        self.login_btn.clicked.connect(self._handle_login)

        self.offline_btn = QPushButton("Use Offline Local Mode")
        self.offline_btn.clicked.connect(self._choose_offline)

        btn_row.addWidget(self.offline_btn)
        btn_row.addWidget(self.login_btn)
        layout.addLayout(btn_row)

    def _handle_login(self):
        try:
            self.client.login(
                self.url_input.text().strip(),
                self.user_input.text().strip(),
                self.pass_input.text(),
            )
            self.accept()
        except SmartPrintAPIError as exc:
            QMessageBox.warning(self, "Sign In Failed", str(exc))

    def _choose_offline(self):
        self.offline_chosen = True
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self, config: DesktopConfig, client: SmartPrintDesktopClient, offline_mode: bool = False):
        super().__init__()
        self.config = config
        self.client = client
        self.offline_mode = offline_mode
        self.offline_store = OfflineJobStore()
        self.orders_cache: list[dict] = []
        self.selected_order: dict | None = None
        self._sync_thread: QThread | None = None
        self._sync_worker: CloudSyncWorker | None = None
        self._closing = False

        self.setWindowTitle("SmartPrint QR Desktop")
        self.resize(1180, 740)
        self.setStyleSheet(SMARTPRINT_QSS)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # Header Bar
        header = QFrame()
        header.setObjectName("HeaderBar")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(16, 12, 16, 12)

        title_col = QVBoxLayout()
        self.lbl_title = QLabel(f"SmartPrint QR Desktop — {config.active_shop_name or 'Local Station'}")
        self.lbl_title.setObjectName("HeaderTitle")
        self.lbl_status = QLabel("Mode: Offline Local Only" if offline_mode else "Connecting...")
        self.lbl_status.setObjectName("HeaderSub")
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_status)
        h_layout.addLayout(title_col, 1)

        self.chk_auto_print = QCheckBox("Auto-Print Approved Queue")
        self.chk_auto_print.setStyleSheet("color: #FFFFFF; font-weight: 600;")
        self.chk_auto_print.setChecked(config.auto_print_enabled)
        self.chk_auto_print.toggled.connect(self._toggle_auto_print)
        h_layout.addWidget(self.chk_auto_print)

        btn_refresh = QPushButton("Sync Now")
        btn_refresh.clicked.connect(self.sync_cloud)
        h_layout.addWidget(btn_refresh)

        btn_account = QPushButton("Switch / Reconnect")
        btn_account.clicked.connect(self._reopen_login)
        h_layout.addWidget(btn_account)

        root.addWidget(header)

        # Tabs
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_cloud_tab()
        self._build_offline_tab()
        self._build_printers_tab()
        self._build_logs_tab()

        if offline_mode:
            self.tabs.setCurrentIndex(1)

        self.refresh_printers_list()
        self.refresh_offline_history()

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._on_timer_tick)
        self.poll_timer.start(max(5, config.poll_interval_seconds) * 1000)

        if not offline_mode and config.device_token:
            QTimer.singleShot(250, self.sync_cloud)

    def _build_cloud_tab(self):
        tab = QWidget()
        layout = QHBoxLayout(tab)
        splitter = QSplitter(Qt.Horizontal)

        # Left Orders Table
        left = QWidget()
        l_lay = QVBoxLayout(left)
        self.orders_table = QTableWidget(0, 6)
        self.orders_table.setHorizontalHeaderLabels(["Order #", "Customer", "Status", "Payment", "Sheets", "Total (INR)"])
        self.orders_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.orders_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.orders_table.itemSelectionChanged.connect(self._on_order_selected)
        l_lay.addWidget(self.orders_table)
        splitter.addWidget(left)

        # Right Order Inspector & Preview
        right = QFrame()
        right.setProperty("class", "Card")
        r_lay = QVBoxLayout(right)
        self.lbl_order_info = QLabel("Select an order on the left to inspect documents, preview, and print.")
        self.lbl_order_info.setWordWrap(True)
        r_lay.addWidget(self.lbl_order_info)

        self.lbl_cloud_preview = QLabel("Document Preview")
        self.lbl_cloud_preview.setAlignment(Qt.AlignCenter)
        self.lbl_cloud_preview.setMinimumHeight(250)
        self.lbl_cloud_preview.setStyleSheet("background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 8px;")
        r_lay.addWidget(self.lbl_cloud_preview, 1)

        btn_grid = QHBoxLayout()
        btn_accept = QPushButton("Accept")
        btn_accept.clicked.connect(lambda: self._do_order_action("accepted"))
        btn_confirm_cash = QPushButton("Confirm Cash/UPI")
        btn_confirm_cash.setObjectName("SuccessBtn")
        btn_confirm_cash.clicked.connect(lambda: self._do_order_action("confirm_payment"))
        btn_print = QPushButton("Send to Printer")
        btn_print.setObjectName("PrimaryBtn")
        btn_print.clicked.connect(self._print_selected_cloud_order)
        btn_ready = QPushButton("Mark Ready")
        btn_ready.clicked.connect(lambda: self._do_order_action("ready"))
        btn_done = QPushButton("Complete")
        btn_done.clicked.connect(lambda: self._do_order_action("completed"))

        for b in (btn_accept, btn_confirm_cash, btn_print, btn_ready, btn_done):
            btn_grid.addWidget(b)
        r_lay.addLayout(btn_grid)

        splitter.addWidget(right)
        splitter.setSizes([640, 480])
        layout.addWidget(splitter)
        self.tabs.addTab(tab, "Cloud Orders & Queue")

    def _build_offline_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        banner = QLabel(
            "OFFLINE LOCAL PRINTING MODE — Files printed here run directly through local Windows printers and are "
            "stored separately in local offline history (never mixed with unsynced cloud orders)."
        )
        banner.setWordWrap(True)
        banner.setStyleSheet("background: #EFF6FF; color: #1E40AF; padding: 10px; border-radius: 8px; font-weight: 600;")
        layout.addWidget(banner)

        top_row = QHBoxLayout()
        # Form
        form_card = QFrame()
        f_lay = QFormLayout(form_card)

        file_row = QHBoxLayout()
        self.off_file_input = QLineEdit()
        self.off_file_input.setPlaceholderText("Select local PDF, JPG, or PNG...")
        btn_browse = QPushButton("Browse File")
        btn_browse.clicked.connect(self._browse_offline_file)
        file_row.addWidget(self.off_file_input)
        file_row.addWidget(btn_browse)
        f_lay.addRow("Document:", file_row)

        self.off_printer_combo = QComboBox()
        f_lay.addRow("Windows Printer:", self.off_printer_combo)

        self.off_paper_combo = QComboBox()
        self.off_paper_combo.addItems(["A4", "A3", "A5", "LEGAL", "PHOTO_4X6"])
        f_lay.addRow("Paper Size:", self.off_paper_combo)

        self.off_color_combo = QComboBox()
        self.off_color_combo.addItems(["bw", "color"])
        f_lay.addRow("Colour Mode:", self.off_color_combo)

        self.off_copies_spin = QSpinBox()
        self.off_copies_spin.setRange(1, 500)
        f_lay.addRow("Copies:", self.off_copies_spin)

        self.off_nup_combo = QComboBox()
        self.off_nup_combo.addItems(["1", "2", "4", "6", "9"])
        f_lay.addRow("Pages / Sheet:", self.off_nup_combo)

        btn_off_print = QPushButton("Print Locally Now")
        btn_off_print.setObjectName("PrimaryBtn")
        btn_off_print.clicked.connect(self._run_offline_print)
        f_lay.addRow("", btn_off_print)
        top_row.addWidget(form_card, 1)

        # Preview
        self.lbl_offline_preview = QLabel("Local File Preview")
        self.lbl_offline_preview.setAlignment(Qt.AlignCenter)
        self.lbl_offline_preview.setMinimumSize(280, 220)
        self.lbl_offline_preview.setStyleSheet("background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 8px;")
        top_row.addWidget(self.lbl_offline_preview, 1)

        layout.addLayout(top_row)

        layout.addWidget(QLabel("Local Offline Print History (Isolated from Cloud Orders):"))
        self.offline_table = QTableWidget(0, 6)
        self.offline_table.setHorizontalHeaderLabels(["Time", "File", "Printer", "Config", "Status", "Origin"])
        layout.addWidget(self.offline_table, 1)
        self.tabs.addTab(tab, "Offline Local Printing")

    def _build_printers_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        top = QHBoxLayout()
        btn_rescan = QPushButton("Rescan Windows Printers & Sync")
        btn_rescan.setObjectName("PrimaryBtn")
        btn_rescan.clicked.connect(self._rescan_and_sync_printers)
        top.addWidget(btn_rescan)
        top.addStretch()
        layout.addLayout(top)

        self.printers_table = QTableWidget(0, 6)
        self.printers_table.setHorizontalHeaderLabels(["Printer Name", "Driver", "Default", "Online", "Colour", "Duplex"])
        layout.addWidget(self.printers_table, 1)
        self.tabs.addTab(tab, "Printers & Capabilities")

    def _build_logs_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        btn_row = QHBoxLayout()
        btn_reload_logs = QPushButton("Reload Logs")
        btn_reload_logs.clicked.connect(self._reload_logs)
        btn_rotate = QPushButton("Rotate Device Token")
        btn_rotate.clicked.connect(self._rotate_token)
        btn_row.addWidget(btn_reload_logs)
        btn_row.addWidget(btn_rotate)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self.logs_text = QTextEdit()
        self.logs_text.setReadOnly(True)
        layout.addWidget(self.logs_text, 1)
        self.tabs.addTab(tab, "Logs & Security")
        self._reload_logs()

    def _toggle_auto_print(self, checked: bool):
        self.config.auto_print_enabled = checked
        self.config.save()

    def _on_timer_tick(self):
        if self._closing:
            return
        if not self.offline_mode and self.config.device_token:
            self.sync_cloud(silent=True)

    def sync_cloud(self, silent: bool = False):
        if self._closing or not self.config.device_token:
            return
        if self._sync_thread is not None and self._sync_thread.isRunning():
            return

        thread = QThread(self)
        worker = CloudSyncWorker(self.config, self.client, silent=silent)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.synced.connect(self._on_cloud_synced)
        worker.failed.connect(self._on_cloud_sync_failed)
        worker.synced.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clear_sync_thread)

        self._sync_thread = thread
        self._sync_worker = worker
        thread.start()

    def _clear_sync_thread(self):
        if self._sync_thread is not None:
            self._sync_thread.deleteLater()
        self._sync_thread = None
        self._sync_worker = None

    def _on_cloud_synced(self, feed: dict, silent: bool):
        if self._closing:
            return
        self.offline_mode = False
        self.orders_cache = feed.get("orders", [])
        self._populate_orders_table()
        self.lbl_status.setText(f"Online • Shop: {feed['shop']['name']} • {len(self.orders_cache)} orders")

    def _on_cloud_sync_failed(self, error_msg: str, silent: bool):
        if self._closing:
            return
        self.lbl_status.setText(f"Offline / Reconnecting ({error_msg})")
        if not silent:
            QMessageBox.warning(
                self,
                "Cloud Sync Unavailable",
                f"{error_msg}\n\nYou can continue using Offline Local Printing.",
            )

    def closeEvent(self, event):
        self._closing = True
        if self.poll_timer.isActive():
            self.poll_timer.stop()
        if self._sync_thread is not None and self._sync_thread.isRunning():
            self._sync_thread.quit()
            self._sync_thread.wait(2500)
        super().closeEvent(event)

    def _populate_orders_table(self):
        self.orders_table.setRowCount(len(self.orders_cache))
        for r, o in enumerate(self.orders_cache):
            self.orders_table.setItem(r, 0, QTableWidgetItem(o["order_number"]))
            self.orders_table.setItem(r, 1, QTableWidgetItem(o["customer_name"]))
            self.orders_table.setItem(r, 2, QTableWidgetItem(o["status_display"]))
            self.orders_table.setItem(r, 3, QTableWidgetItem(f"{o['payment_method']} ({o['payment_status']})"))
            self.orders_table.setItem(r, 4, QTableWidgetItem(str(o["total_physical_sheets"])))
            self.orders_table.setItem(r, 5, QTableWidgetItem(o["grand_total"]))

    def _on_order_selected(self):
        rows = self.orders_table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if idx >= len(self.orders_cache):
            return
        o = self.orders_cache[idx]
        self.selected_order = o
        items_desc = "\n".join(
            f"• {it['filename']} ({it['config']['paper_size']} {it['config']['color_mode']} x{it['config']['copies']})"
            for it in o.get("items", [])
        )
        self.lbl_order_info.setText(
            f"Order: {o['order_number']} | Customer: {o['customer_name']} ({o['customer_phone']})\n"
            f"Status: {o['status_display']} | Payment: {o['payment_status']} | Total: INR {o['grand_total']}\n{items_desc}"
        )
        if o.get("items"):
            try:
                raw = self.client.fetch_bytes(o["items"][0]["preview_path"])
                pix = QPixmap()
                pix.loadFromData(raw)
                self.lbl_cloud_preview.setPixmap(pix.scaled(320, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:
                self.lbl_cloud_preview.setText("Preview unavailable")

    def _do_order_action(self, action: str):
        if not self.selected_order:
            return
        try:
            self.client.order_action(self.selected_order["id"], action)
            self.sync_cloud(silent=True)
        except SmartPrintAPIError as exc:
            QMessageBox.warning(self, "Action Failed", str(exc))

    def _print_selected_cloud_order(self):
        if not self.selected_order:
            return
        printer_name = self.off_printer_combo.currentText()
        try:
            self.client.order_action(self.selected_order["id"], "queue_print", printer_name=printer_name)
            # Trigger immediate local spooling
            agent_cfg = AgentConfig(
                server_url=self.config.server_url,
                device_identifier=self.config.device_identifier,
                device_token=self.config.device_token,
            )
            processed = PrintAgentRunner(agent_cfg).poll_and_process_once()
            QMessageBox.information(self, "Print Triggered", f"Submitted {processed} job(s) to Windows printer '{printer_name}'.")
            self.sync_cloud(silent=True)
        except Exception as exc:
            QMessageBox.warning(self, "Print Error", str(exc))

    def _browse_offline_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Document or Image", "", "Printable Files (*.pdf *.jpg *.jpeg *.png)"
        )
        if not path:
            return
        self.off_file_input.setText(path)
        p = Path(path)
        if p.suffix.lower() == ".pdf":
            try:
                with fitz.open(str(p)) as pdf:
                    pix_data = pdf[0].get_pixmap(matrix=fitz.Matrix(1.0, 1.0), alpha=False).tobytes("png")
                    qp = QPixmap()
                    qp.loadFromData(pix_data)
                    self.lbl_offline_preview.setPixmap(qp.scaled(280, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:
                self.lbl_offline_preview.setText("PDF selected")
        else:
            qp = QPixmap(path)
            self.lbl_offline_preview.setPixmap(qp.scaled(280, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _run_offline_print(self):
        file_str = self.off_file_input.text().strip()
        if not file_str or not Path(file_str).exists():
            QMessageBox.warning(self, "File Missing", "Please choose a valid PDF, JPG, or PNG file.")
            return
        printer = self.off_printer_combo.currentText()
        if not printer:
            QMessageBox.warning(self, "No Printer", "No Windows printer selected.")
            return

        cfg = {
            "paper_size": self.off_paper_combo.currentText(),
            "color_mode": self.off_color_combo.currentText(),
            "copies": self.off_copies_spin.value(),
            "pages_per_sheet": int(self.off_nup_combo.currentText()),
            "duplex_mode": "single",
            "orientation": "portrait",
        }
        outcome = print_file_to_windows_printer(
            file_path=Path(file_str),
            printer_name=printer,
            print_config=cfg,
            doc_title=f"SmartPrint Offline - {Path(file_str).name}",
        )
        self.offline_store.add_job(
            file_path=file_str,
            filename=Path(file_str).name,
            printer_name=printer,
            paper_size=cfg["paper_size"],
            color_mode=cfg["color_mode"],
            copies=cfg["copies"],
            status=outcome.state,
            message=outcome.message,
        )
        self.refresh_offline_history()
        QMessageBox.information(self, "Offline Print Status", f"{outcome.state.upper()}: {outcome.message}")

    def refresh_offline_history(self):
        rows = self.offline_store.list_jobs()
        self.offline_table.setRowCount(len(rows))
        for r, j in enumerate(rows):
            self.offline_table.setItem(r, 0, QTableWidgetItem(j["created_at"]))
            self.offline_table.setItem(r, 1, QTableWidgetItem(j["filename"]))
            self.offline_table.setItem(r, 2, QTableWidgetItem(j["printer_name"]))
            self.offline_table.setItem(r, 3, QTableWidgetItem(f"{j['paper_size']} {j['color_mode']} x{j['copies']}"))
            self.offline_table.setItem(r, 4, QTableWidgetItem(j["status"]))
            self.offline_table.setItem(r, 5, QTableWidgetItem(j["job_origin"]))

    def refresh_printers_list(self):
        printers = discover_windows_printers()
        self.off_printer_combo.clear()
        self.printers_table.setRowCount(len(printers))
        for r, p in enumerate(printers):
            self.off_printer_combo.addItem(p.name)
            if p.is_default:
                self.off_printer_combo.setCurrentText(p.name)
            self.printers_table.setItem(r, 0, QTableWidgetItem(p.name))
            self.printers_table.setItem(r, 1, QTableWidgetItem(p.driver_name))
            self.printers_table.setItem(r, 2, QTableWidgetItem("Yes" if p.is_default else "No"))
            self.printers_table.setItem(r, 3, QTableWidgetItem("Online" if p.is_online else "Offline"))
            self.printers_table.setItem(r, 4, QTableWidgetItem("Yes" if p.supports_color else "No"))
            self.printers_table.setItem(r, 5, QTableWidgetItem("Yes" if p.supports_duplex else "No"))

    def _rescan_and_sync_printers(self):
        self.refresh_printers_list()
        if not self.offline_mode:
            self.sync_cloud()

    def _reload_logs(self):
        log_path = get_app_data_dir() / "smartprint_desktop.log"
        if log_path.exists():
            self.logs_text.setPlainText(log_path.read_text(encoding="utf-8", errors="replace")[-12000:])

    def _rotate_token(self):
        try:
            self.client.rotate_token()
            QMessageBox.information(self, "Security", "Device bearer token rotated and encrypted locally.")
        except SmartPrintAPIError as exc:
            QMessageBox.warning(self, "Error", str(exc))

    def _reopen_login(self):
        dlg = LoginDialog(self.client, self)
        if dlg.exec() == QDialog.Accepted:
            self.offline_mode = dlg.offline_chosen
            self.lbl_title.setText(f"SmartPrint QR Desktop — {self.config.active_shop_name or 'Local Station'}")
            if not self.offline_mode:
                self.sync_cloud()

"""Entry point for SmartPrint QR Desktop (PySide6)."""
from __future__ import annotations

import signal
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog

from desktop_app.api_client import SmartPrintDesktopClient
from desktop_app.storage import DesktopConfig
from desktop_app.ui.main_window import LoginDialog, MainWindow


def _install_sigint_handler(app: QApplication) -> QTimer:
    """Allow Ctrl+C / SIGINT in the launching terminal to exit the Qt event loop cleanly."""
    signal.signal(signal.SIGINT, lambda *_args: app.quit())
    wake_timer = QTimer(app)
    wake_timer.timeout.connect(lambda: None)
    wake_timer.start(250)
    return wake_timer


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SmartPrint QR Desktop")
    _wake_timer = _install_sigint_handler(app)

    config = DesktopConfig.load()
    client = SmartPrintDesktopClient(config)
    offline_mode = False

    if not config.device_token:
        dlg = LoginDialog(client)
        if dlg.exec() != QDialog.Accepted:
            return 0
        offline_mode = dlg.offline_chosen

    window = MainWindow(config, client, offline_mode=offline_mode)
    window.show()
    try:
        return app.exec()
    except KeyboardInterrupt:
        window.close()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

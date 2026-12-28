"""Entry point for SmartPrint QR Desktop (PySide6)."""
from __future__ import annotations

import sys
from PySide6.QtWidgets import QApplication, QDialog

from desktop_app.api_client import SmartPrintDesktopClient
from desktop_app.storage import DesktopConfig
from desktop_app.ui.main_window import LoginDialog, MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SmartPrint QR Desktop")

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
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

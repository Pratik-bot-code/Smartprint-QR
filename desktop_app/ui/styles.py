"""SmartPrint QR Desktop Qt Stylesheet."""

SMARTPRINT_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #F8FAFC;
    color: #0F172A;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QFrame#HeaderBar {
    background-color: #0F2744;
    color: #FFFFFF;
    border-radius: 10px;
}

QLabel#HeaderTitle {
    color: #FFFFFF;
    font-size: 17px;
    font-weight: 700;
}

QLabel#HeaderSub {
    color: #CBD5E1;
    font-size: 12px;
}

QFrame.Card {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}

QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    color: #0F2744;
    font-weight: 600;
    padding: 7px 14px;
    border-radius: 8px;
}

QPushButton:hover {
    border-color: #2563EB;
    color: #2563EB;
    background-color: #EFF6FF;
}

QPushButton#PrimaryBtn {
    background-color: #2563EB;
    border: none;
    color: #FFFFFF;
}

QPushButton#PrimaryBtn:hover {
    background-color: #1D4ED8;
}

QPushButton#SuccessBtn {
    background-color: #059669;
    border: none;
    color: #FFFFFF;
}

QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    gridline-color: #F1F5F9;
    selection-background-color: #DBEAFE;
    selection-color: #0F2744;
}

QHeaderView::section {
    background-color: #F1F5F9;
    color: #334155;
    font-weight: 700;
    padding: 6px;
    border: none;
}

QTabWidget::pane {
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    background: #FFFFFF;
}

QTabBar::tab {
    background: #E2E8F0;
    color: #334155;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background: #FFFFFF;
    color: #2563EB;
}
"""

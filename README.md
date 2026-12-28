# SmartPrint QR – Complete QR-Based Printing Management Platform

**SmartPrint QR** is a commercial-grade, multi-shop SaaS printing platform built with **Python 3.12**, **Django 5.2**, **PostgreSQL**, **Bootstrap 5**, **PySide6**, and a native **Windows Print Agent**.

Customers scan a printing shop's counter QR code on their phone—no app installation needed—to upload PDFs or photos, configure paper/colour/duplex/pages/N-up, use the built-in Passport Photo & ID Card Studio, see server-calculated prices, pay via verified UPI or Cash at Counter, and track their order live. Shop owners manage orders, pricing, printers, reports, and staff in the web dashboard or via the **SmartPrint QR Desktop** Windows app.

---

## Core Modules

- **Multi-Shop SaaS Backend (`apps/shops`, `apps/core`):** Atomic shop registration with automatic login, normalized email/phone duplicate protection, database-backed persistent sessions, password reset workflow, `repair_accounts` DB integrity command, role-based staff permissions, customer & payment directories, profile/password management, and immutable audit logs.
- **Shop QR System (`apps/shops/services.py`):** Unique cryptographic shop QR codes (`PNG` + printable A4 counter standee `PDF`) served through authenticated shop endpoints, plus scan analytics.
- **Private Document Pipeline & Photo Studio (`apps/documents`):** Magic-byte + PyMuPDF/Pillow validation, encrypted-PDF rejection, private storage outside webroot, short-lived signed access links, scheduled retention cleanup, Indian/US Passport Photo sheets (4x6 / A4), background replacement, scan enhance, and CR80 Aadhaar/PAN print layout.
- **Dynamic Pricing Engine (`apps/pricing`):** Configurable rates by paper size (`A4`, `A3`, `A5`, `Legal`, `Photo 4x6`, `Photo A4`), paper type, B&W/Colour, single/double-sided, N-up imposition, finishing services, bulk/shop discounts, minimum order charge, and tax. Freezes a full price snapshot on every order.
- **UPI & Cash Payments (`apps/payments`):** Razorpay UPI checkout + HMAC-SHA256 verification + signed webhook handler (plus Test Mode Simulator for local dev), optional Static Shop UPI QR (manual verification), and Cash at Counter (remains unpaid until staff confirms).
- **Shop Admin Dashboard (`apps/orders/dashboard_views.py`):** Real-time KPIs, search/filter/pagination, document previews, accept/reject/complete/refund controls, CSV & PDF sales reports.
- **Windows Print Agent (`print_agent/`):** Discovers Windows printers & driver capabilities (`win32print`), authenticates via rotating SHA-256 device tokens + Windows DPAPI local storage, prints PDFs/images via GDI, and prevents duplicate printing via `NEEDS_VERIFICATION` state handling.
- **SmartPrint QR Desktop (`desktop_app/`):** Standalone PySide6 Windows app with cloud order sync, document preview, one-click printing, and an isolated **Offline Local Printing** mode.

---

## Quick Start (Windows Development with Python 3.12)

1. **Activate the `.venv` virtual environment (Python 3.12):**
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
2. **Apply database migrations & seed demo shop:**
   ```powershell
   .\.venv\Scripts\python.exe manage.py migrate
   .\.venv\Scripts\python.exe manage.py seed_demo
   ```
   - Demo Shop Owner Login: `demo_owner` / `SmartPrintDemo#2026`
3. **Start the Django development server:**
   ```powershell
   .\.venv\Scripts\python.exe manage.py runserver
   ```
   Open `http://127.0.0.1:8000/`.
4. **Launch the Windows Desktop Application:**
   ```powershell
   .\.venv\Scripts\python.exe -m desktop_app.main
   ```
5. **Run the Automated Test Suite:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest
   ```

---

## Documentation
- [System Architecture](docs/ARCHITECTURE.md)
- [Production Deployment (Linux VPS, PostgreSQL, Redis, Celery, Gunicorn, Nginx)](docs/DEPLOYMENT.md)
- [Windows Desktop App & Print Agent Guide (PyInstaller & Startup)](docs/DESKTOP_AND_AGENT.md)
- [Security Audit Report](docs/SECURITY_AUDIT.md)
- [Project Status & Roadmap](PROJECT_STATUS.md)

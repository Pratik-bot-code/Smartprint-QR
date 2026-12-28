# SmartPrint QR – Testing & Verification Report

**Test Run Date:** 2026-12-28
**Python Interpreter:** `.venv\Scripts\python.exe` (Python 3.12.0)
**Framework:** Django 5.2.20 / pytest 9.2.0 / pytest-django 4.14.0

## 1. Automated Test Suite Results (`pytest`)

- **Command:** `.\.venv\Scripts\python.exe -m pytest`
- **Outcome:** **19 passed, 0 failed** (Duration: 27.75s)

| Test Suite | Scope Verified | Result |
| --- | --- | --- |
| `tests/test_auth_and_isolation.py` | Shop registration & QR creation, QR scan increment & redirect, strict multi-shop isolation (cross-shop order/switch blocked with 404) | 3 passed |
| `tests/test_documents_and_security.py` | Real PDF/JPEG validation & page counting, spoofed extension & corrupt JPEG rejection, short-lived signed access & cross-session 403 block, non-destructive rotation | 4 passed |
| `tests/test_pricing_engine.py` | Page range/odd/even validation, server-side duplex + N-up + extra services + minimum order + tax calculation | 2 passed |
| `tests/test_orders_and_payments.py` | Client price tampering ignored, immutable price snapshot, order idempotency key, Razorpay HMAC-SHA256 verification, signed webhook replay protection, Cash-at-Counter unpaid until staff confirmation | 3 passed |
| `tests/test_photo_studio.py` | Indian Passport 35x45mm 4x6 sheet (8 photos), studio background & adjustments keeping original intact, Aadhaar/PAN CR80 A4 sheet | 1 passed |
| `tests/test_printing_agent_api.py` | Unapproved orders blocked from queuing, agent heartbeat/printer sync, job claim & private download, `NEEDS_VERIFICATION` duplicate-print prevention, staff retry & token rotation | 1 passed |
| `tests/test_dashboard_reports_and_desktop.py` | Dashboard overview, CSV & ReportLab PDF exports, Desktop API login & orders feed, expired draft cleanup, PySide6 & agent imports | 3 passed |
| `tests/test_desktop_and_agent_local.py` | Isolated SQLite offline job store, real Windows printer discovery (`win32print`) & real GDI spooling to `Microsoft Print to PDF` | 2 passed |

## 2. Known Environment Notes & Limitations

- **PostgreSQL & Redis in Local Dev:** `C:\Program Files\PostgreSQL\19` is present on the host, while local TCP ports `5432` and `6379` were not listening during sandbox checks, so the local test run used `config.settings.dev` (`SQLite` + `CELERY_TASK_ALWAYS_EAGER=True`). Production deployment (`config.settings.prod`) requires `DATABASE_URL` pointing to PostgreSQL and `CELERY_BROKER_URL` pointing to Redis.
- **Physical Printer Paper Output:** End-to-end Windows spooling was verified against the real `Microsoft Print to PDF` Windows driver producing a non-empty PDF output; physical ink-on-paper output on `Canon G2030 series` requires interactive verification by the shop operator.
- **Payment Gateway Live Mode:** UPI gateway verification and webhook signatures were exercised using HMAC-SHA256 and the Test Mode Simulator; live Razorpay transactions require setting `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` in `.env`.
- **PyInstaller Packaging:** `desktop_app/build_desktop.spec` and `print_agent/build_agent.spec` are prepared for building `SmartPrintQRDesktop.exe` and `SmartPrintQRAgent.exe` on Windows.

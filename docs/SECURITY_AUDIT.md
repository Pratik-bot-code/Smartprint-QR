# SmartPrint QR – Security Audit Report

**Audit Date:** 2026-12-28
**Scope:** Django Web Backend, Multi-Shop SaaS Isolation, Document Upload/Storage, Payment Integrity, Windows Print Agent & Desktop Auth

| Control Area | Implementation Verified | Status |
| --- | --- | --- |
| Password & Session Security | Django PBKDF2/Argon2 password hashing, minimum 10-char password validator, `SESSION_COOKIE_HTTPONLY=True`, `CSRF_COOKIE_HTTPONLY=True`, `SameSite=Lax`, `X_FRAME_OPTIONS=DENY` | Passed |
| Production Hardening | `config/settings/prod.py` enforces `DEBUG=False`, rejects dev secret key, enforces `ALLOW_RAZORPAY_TEST_SIMULATOR=False`, HSTS, SSL redirect, secure cookies | Passed |
| Multi-Shop Tenant Isolation | `ActiveShopMiddleware` validates `ShopStaff(user, is_active=True)`; `dashboard` queries filter strictly by `shop=active_shop`; cross-shop access returns 404/403 (tested) | Passed |
| File Upload Validation | Extension allowlist + magic-byte checks (`%PDF-`, JPEG `FF D8 FF`, PNG `\x89PNG`) + full `PyMuPDF`/`Pillow` parse + encrypted PDF rejection + size caps | Passed |
| Private Document Storage | Stored in `PRIVATE_MEDIA_ROOT` outside webroot; Nginx explicitly denies `/private_media/`; accessed via `TimestampSigner` short-lived signed URLs + session/staff authorization | Passed |
| Document Privacy & Retention | Configurable `document_retention_hours`; Celery beat task `cleanup_expired_documents_task` deletes expired drafts/completed files | Passed |
| Price Integrity | All rates, N-up, duplex, discounts, min order, and tax calculated server-side (`apps/pricing/services.py`); tampered client totals ignored; snapshot frozen in `Order.price_snapshot` | Passed |
| Payment & Webhook Security | Razorpay HMAC-SHA256 verification on checkout callback and `X-Razorpay-Signature` webhook; `uniq_payment_external_event` prevents replay; Cash/Static UPI QR require explicit staff confirmation | Passed |
| Print Agent Security & Duplicate Prevention | SHA-256 hashed bearer tokens + token rotation + Windows DPAPI local encryption; `idempotency_key` + atomic leases + `NEEDS_VERIFICATION` gate prevents duplicate printing | Passed |
| Secrets Hygiene | No hardcoded live API keys, passwords, or secrets in code; `.env` ignored in `.gitignore` | Passed |

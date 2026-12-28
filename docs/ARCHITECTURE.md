# SmartPrint QR – System Architecture

## 1. High-Level Ecosystem

```
+-----------------------+        HTTPS        +-----------------------------------+
| Customer Mobile/Web   | <-----------------> | SmartPrint QR Web & REST API      |
| (Scan Shop QR Code)   |                     | (Django 5.2 + DRF + Bootstrap 5)  |
+-----------------------+                     +-----------------+-----------------+
                                                                |
                                        +-----------------------+-----------------------+
                                        |                       |                       |
                                        v                       v                       v
                              +------------------+    +------------------+    +------------------+
                              | PostgreSQL DB    |    | Redis + Celery   |    | Private Storage  |
                              | (Multi-Shop SaaS)|    | (PDF, Cleanup,   |    | (Documents,      |
                              +------------------+    |  Notifications)  |    |  Signed Access)  |
                                                      +------------------+    +------------------+
                                                                ^
                                                                | HTTPS + Device Token + Rotation
                                        +-----------------------+-----------------------+
                                        |                                               |
                                        v                                               v
                              +------------------+                            +------------------+
                              | Windows Print    |                            | SmartPrint QR    |
                              | Agent (Service)  |                            | Desktop (PySide6)|
                              +--------+---------+                            +--------+---------+
                                       |                                               |
                                       +-----------------------+-----------------------+
                                                               |
                                                               v
                                                   +-----------------------+
                                                   | Windows Print Spooler |
                                                   | (Canon / HP / PDF)    |
                                                   +-----------------------+
```

## 2. Multi-Shop SaaS Isolation Model

Every tenant-owned model (`ShopSettings`, `ShopStaff`, `ShopQRCode`, `UploadedDocument`, `PricingRule`, `Order`, `Payment`, `Printer`, `PrintAgentDevice`, `PrintJob`, `NotificationTemplate`, `AuditLog`) is directly linked to a `Shop`.
- Staff/Owner queries are scoped through `ShopStaff` membership and active shop context (`request.active_shop`).
- Customer anonymous sessions are bound to an opaque cryptographic `customer_session_token` cookie and per-order `tracking_token` so customers can only view their own uploaded drafts and their own submitted order status—never another customer's or another shop's documents.
- Print Agents and Desktop Apps authenticate with shop-scoped device credentials and rotating bearer tokens.

## 3. Print Job State Machine (Duplicate Print Prevention)

`QUEUED` -> `ASSIGNED` -> `DOWNLOADED` -> `SUBMITTED_TO_SPOOLER` -> `SPOOLED` -> `COMPLETED` / `NEEDS_VERIFICATION` / `FAILED` / `CANCELLED`

- Only orders whose payment/approval policy allows printing (e.g., `verified_paid` for UPI, or `staff_approved` for Cash-at-Counter) can generate `PrintJob` records.
- Every job carries an `idempotency_key` (`order_item_id + attempt_generation`) and a `lease_expires_at` timestamp.
- If a job enters `SUBMITTED_TO_SPOOLER` or `SPOOLED` and the connection drops or the physical printer jams, the job transitions to `NEEDS_VERIFICATION`. Automatic retry is blocked until an authorized staff member confirms the physical outcome, preventing duplicate printing.

## 4. Security Architecture

- **File Upload Defense-in-Depth:** Extension allowlist + magic-byte signature inspection (`%PDF-`, JPEG `FF D8 FF`, PNG `\x89PNG\r\n\x1a\n`) + full parser validation (`PyMuPDF`/`Pillow`) + strict size/page limits + non-executable private storage outside webroot.
- **Price Integrity:** Client sends configuration choices (`paper_size`, `color_mode`, `duplex_mode`, `page_selection`, `copies`, `pages_per_sheet`, `extras`); backend recalculates exact printable pages, sheets, subtotal, discount, tax, minimum order charge, and grand total, storing an immutable JSON snapshot on `Order`.
- **Payment Integrity:** Razorpay order creation and server-side HMAC-SHA256 signature verification + signed webhook verification with idempotent transaction recording. Static Shop UPI QR is clearly labeled `UNVERIFIED_MANUAL_UPI` until staff verifies and marks receipt. Cash orders remain `UNPAID` until staff confirms cash collection.

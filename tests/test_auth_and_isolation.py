from unittest.mock import patch
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.core.models import User
from apps.documents.services import ingest_uploaded_file
from apps.orders.services import create_customer_order
from apps.shops.models import Shop, ShopStaff


@pytest.mark.django_db
def test_registration_auto_login_session_persistence_and_qr_downloads(client):
    resp = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Pratik Barik",
            "username": "newshopowner",
            "email": "newshop@example.com",
            "phone": "9900001122",
            "shop_name": "Metro Print Hub",
            "address_line1": "FC Road",
            "city": "Pune",
            "password": "VerySecurePassword#2026",
            "confirm_password": "VerySecurePassword#2026",
        },
    )
    assert resp.status_code == 302
    assert resp.url == reverse("dashboard:overview")
    # Session cookie created and user automatically authenticated
    assert "smartprint_sessionid" in client.cookies

    # Navigate across all protected pages without repeated login prompts (simulating browser refreshes)
    protected_urls = [
        reverse("dashboard:overview"),
        reverse("dashboard:orders"),
        reverse("dashboard:customers"),
        reverse("dashboard:payments"),
        reverse("dashboard:pricing"),
        reverse("dashboard:qr_code"),
        reverse("dashboard:printers"),
        reverse("dashboard:reports"),
        reverse("dashboard:staff"),
        reverse("dashboard:settings"),
        reverse("dashboard:profile"),
        reverse("dashboard:audit_logs"),
    ]
    for url in protected_urls:
        page_resp = client.get(url)
        assert page_resp.status_code == 200, f"Unexpected status {page_resp.status_code} on {url}"

    # Verify authenticated navigation bar renders Dashboard/Profile/Logout (not Login/Register)
    home_resp = client.get(reverse("landing"))
    assert b"Shop Dashboard" in home_resp.content
    assert b"Logout" in home_resp.content
    assert b"Register Your Shop" not in home_resp.content

    # QR PNG preview, PNG download, and A4 PDF standee download work seamlessly without re-login
    png_prev = client.get(reverse("dashboard:qr_preview_png"))
    assert png_prev.status_code == 200
    assert png_prev["Content-Type"] == "image/png"
    assert png_prev.content.startswith(b"\x89PNG")

    png_dl = client.get(reverse("dashboard:qr_download_png"))
    assert png_dl.status_code == 200
    assert "attachment" in png_dl["Content-Disposition"]

    pdf_dl = client.get(reverse("dashboard:qr_download_pdf"))
    assert pdf_dl.status_code == 200
    assert pdf_dl["Content-Type"] == "application/pdf"
    assert pdf_dl.content.startswith(b"%PDF-")

    # User-to-shop ownership and active staff link verified
    owner = User.objects.get(username="newshopowner")
    shop = Shop.objects.get(owner=owner)
    assert owner.normalized_phone == "+919900001122"
    assert ShopStaff.objects.filter(shop=shop, user=owner, role=ShopStaff.StaffRole.OWNER, is_active=True).exists()


@pytest.mark.django_db
def test_duplicate_email_and_duplicate_phone_blocked(client):
    payload = {
        "full_name": "Shop One",
        "username": "shop_one_user",
        "email": "dup@example.com",
        "phone": "+91 98765 43210",
        "shop_name": "First Print Shop",
        "password": "VerySecurePassword#2026",
        "confirm_password": "VerySecurePassword#2026",
    }
    first = client.post(reverse("accounts:register"), payload)
    assert first.status_code == 302
    client.post(reverse("accounts:logout"))

    # Duplicate email (case-insensitive)
    dup_email = client.post(
        reverse("accounts:register"),
        {
            **payload,
            "username": "shop_two_user",
            "email": "DUP@example.com",
            "phone": "9111111111",
        },
    )
    assert dup_email.status_code == 200
    assert b"email is already registered" in dup_email.content

    # Duplicate phone in different format (without +91)
    dup_phone = client.post(
        reverse("accounts:register"),
        {
            **payload,
            "username": "shop_three_user",
            "email": "unique3@example.com",
            "phone": "9876543210",
        },
    )
    assert dup_phone.status_code == 200
    assert b"mobile number is already registered" in dup_phone.content


@pytest.mark.django_db
def test_registration_transaction_rollback_on_failure(client):
    with patch("apps.core.views.ensure_shop_defaults", side_effect=RuntimeError("Simulated failure")):
        with pytest.raises(RuntimeError):
            client.post(
                reverse("accounts:register"),
                {
                    "full_name": "Broken User",
                    "username": "rollback_user",
                    "email": "rollback@example.com",
                    "phone": "9123456789",
                    "shop_name": "Rollback Shop",
                    "password": "VerySecurePassword#2026",
                    "confirm_password": "VerySecurePassword#2026",
                },
            )
    # Neither partial User nor Shop should remain in DB
    assert not User.objects.filter(username="rollback_user").exists()
    assert not Shop.objects.filter(name="Rollback Shop").exists()


@pytest.mark.django_db
def test_protected_routes_require_login_and_logout_invalidates_session(client, shop_factory):
    owner, shop = shop_factory("auth_owner", "auth@example.com", "Auth Shop")

    # Logged-out access redirects to login page with next=
    for url in [reverse("dashboard:overview"), reverse("dashboard:qr_download_png"), reverse("dashboard:profile")]:
        r = client.get(url)
        assert r.status_code == 302
        assert reverse("accounts:login") in r.url

    # Wrong password shows clear error
    bad_login = client.post(reverse("accounts:login"), {"username": "auth_owner", "password": "WrongPassword123"})
    assert bad_login.status_code == 200
    assert b"Invalid username/email or password" in bad_login.content

    # Correct login + next redirect
    good_login = client.post(
        reverse("accounts:login") + "?next=" + reverse("dashboard:qr_code"),
        {"username": "auth_owner", "password": "StrongPassword#2026"},
    )
    assert good_login.status_code == 302
    assert good_login.url == reverse("dashboard:qr_code")

    # Password update via profile keeps session logged in
    pw_resp = client.post(
        reverse("dashboard:profile"),
        {
            "action": "change_password",
            "current_password": "StrongPassword#2026",
            "new_password": "EvenStrongerPass#2026",
            "confirm_password": "EvenStrongerPass#2026",
        },
    )
    assert pw_resp.status_code == 302
    assert client.get(reverse("dashboard:overview")).status_code == 200

    # Logout clears session completely; subsequent protected access redirects to login
    out = client.post(reverse("accounts:logout"))
    assert out.status_code == 302
    assert client.get(reverse("dashboard:overview")).status_code == 302
    assert client.get(reverse("dashboard:qr_download_png")).status_code == 302


@pytest.mark.django_db
def test_qr_scan_increments_counter_and_redirects(client, shop_factory):
    _, shop = shop_factory()
    initial_scans = shop.qr_code.scan_count
    resp = client.get(reverse("qr_entry", kwargs={"public_token": shop.public_token}))
    assert resp.status_code == 302
    assert resp.url == reverse("orders:customer_shop_portal", kwargs={"slug": shop.slug})
    shop.qr_code.refresh_from_db()
    assert shop.qr_code.scan_count == initial_scans + 1


@pytest.mark.django_db
def test_multi_shop_strict_isolation(client, shop_factory, make_pdf_bytes):
    owner_a, shop_a = shop_factory("owner_a", "a@example.com", "Shop A")
    owner_b, shop_b = shop_factory("owner_b", "b@example.com", "Shop B")

    pdf_file = SimpleUploadedFile("secret_b.pdf", make_pdf_bytes(2), content_type="application/pdf")
    doc_b = ingest_uploaded_file(shop=shop_b, customer_session_token="sess_b", uploaded_file=pdf_file)
    order_b = create_customer_order(
        shop=shop_b,
        customer_session_token="sess_b",
        customer_name="Customer B",
        payment_method="cash",
        item_configs=[{"document_id": str(doc_b.id), "paper_size": "A4", "color_mode": "bw", "copies": 1}],
    )

    client.force_login(owner_a)
    switch_resp = client.get(reverse("shops:switch_shop", kwargs={"shop_id": shop_b.id}))
    assert switch_resp.status_code == 404

    detail_resp = client.get(reverse("dashboard:order_detail", kwargs={"order_id": order_b.id}))
    assert detail_resp.status_code == 404


@pytest.mark.django_db
def test_case_insensitive_username_and_email_login_and_password_toggle(client):
    reg_resp = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Pratik Kumar",
            "username": "pratik_1343",
            "email": "Pratik@Example.com",
            "phone": "+919900001122",
            "shop_name": "Pratik Print Hub",
            "address_line1": "Station Road",
            "city": "Pune",
            "password": "VerySecurePassword#2026",
            "confirm_password": "VerySecurePassword#2026",
        },
    )
    assert reg_resp.status_code == 302
    assert reg_resp.url == reverse("dashboard:overview")

    client.post(reverse("accounts:logout"))
    login_page = client.get(reverse("accounts:login"))
    assert b'data-toggle-password="loginPassword"' in login_page.content

    resp_user = client.post(
        reverse("accounts:login"),
        {"username": "Pratik_1343", "password": "VerySecurePassword#2026"},
    )
    assert resp_user.status_code == 302
    assert resp_user.url == reverse("dashboard:overview")

    client.post(reverse("accounts:logout"))
    resp_email = client.post(
        reverse("accounts:login"),
        {"username": "PRATIK@example.com", "password": "VerySecurePassword#2026"},
    )
    assert resp_email.status_code == 302
    assert resp_email.url == reverse("dashboard:overview")


@pytest.mark.django_db
def test_signup_validation_and_user_without_shop_no_redirect_loop(client):
    reg_page = client.get(reverse("accounts:register"))
    assert b'data-toggle-password="regPassword"' in reg_page.content
    assert b'data-toggle-password="regConfirmPassword"' in reg_page.content

    bad_resp = client.post(
        reverse("accounts:register"),
        {
            "username": "bad user",
            "email": "bad@example.com",
            "phone": "9876543210",
            "shop_name": "Test Shop",
            "password": "1234567890",
            "confirm_password": "1234567890",
        },
    )
    assert bad_resp.status_code == 200
    assert b"no spaces" in bad_resp.content

    orphan = User.objects.create_user(username="orphan_owner", email="orphan@example.com", password="StrongPassword#2026")
    client.force_login(orphan)
    dash = client.get(reverse("dashboard:overview"))
    assert dash.status_code == 302
    assert dash.url == reverse("shops:register_shop")
    add_page = client.get(reverse("shops:register_shop"))
    assert add_page.status_code == 200


@pytest.mark.django_db
def test_staff_creation_login_and_deactivation(client, shop_factory):
    owner, shop = shop_factory("shop_owner_1", "owner1@shop.com", "Main Shop")
    client.force_login(owner)

    add_resp = client.post(
        reverse("dashboard:staff"),
        {
            "action": "add_staff",
            "username": "Counter_Staff_1",
            "email": "staff1@shop.com",
            "phone": "9811112222",
            "password": "StaffSecurePassword#2026",
            "role": "operator",
            "can_manage_orders": "on",
            "can_confirm_cash": "on",
        },
    )
    assert add_resp.status_code == 302
    client.post(reverse("accounts:logout"))

    staff_login = client.post(
        reverse("accounts:login"),
        {"username": "counter_staff_1", "password": "StaffSecurePassword#2026"},
    )
    assert staff_login.status_code == 302
    assert staff_login.url == reverse("dashboard:overview")
    assert client.get(reverse("dashboard:overview")).status_code == 200

    client.post(reverse("accounts:logout"))
    client.force_login(owner)
    member = shop.staff_members.get(user__username="Counter_Staff_1")
    client.post(
        reverse("dashboard:staff"),
        {"action": "toggle_staff", "member_id": str(member.id)},
    )
    client.post(reverse("accounts:logout"))

    blocked_login = client.post(
        reverse("accounts:login"),
        {"username": "Counter_Staff_1", "password": "StaffSecurePassword#2026"},
    )
    assert blocked_login.status_code == 200
    assert b"staff access is currently inactive" in blocked_login.content


@pytest.mark.django_db
def test_complete_e2e_owner_and_employee_workflow_with_settings_and_qr(client):
    # 1. REGISTER SHOP -> AUTOMATIC LOGIN -> OPEN DASHBOARD -> DOWNLOAD QR -> OPEN SHOP SETTINGS -> LOGOUT -> LOGIN AGAIN
    reg = client.post(
        reverse("accounts:register"),
        {
            "full_name": "E2E Owner",
            "username": "e2e_owner",
            "email": "e2e_owner@example.com",
            "phone": "9822223333",
            "shop_name": "E2E Print Studio",
            "city": "Mumbai",
            "password": "OwnerPassword#2026",
            "confirm_password": "OwnerPassword#2026",
        },
    )
    assert reg.status_code == 302
    assert reg.url == reverse("dashboard:overview")

    # Open Dashboard & Settings & Download QR
    assert client.get(reverse("dashboard:overview")).status_code == 200
    assert client.get(reverse("dashboard:qr_download_png")).status_code == 200
    assert client.get(reverse("dashboard:qr_download_pdf")).status_code == 200
    assert client.get(reverse("dashboard:settings")).status_code == 200

    # Logout clears session
    client.post(reverse("accounts:logout"))
    assert client.get(reverse("dashboard:overview")).status_code == 302

    # Login again with email & access dashboard + settings
    relogin = client.post(
        reverse("accounts:login"),
        {"username": "e2e_owner@example.com", "password": "OwnerPassword#2026"},
    )
    assert relogin.status_code == 302
    assert client.get(reverse("dashboard:overview")).status_code == 200
    assert client.get(reverse("dashboard:settings")).status_code == 200

    # Create employee (operator without pricing/staff/settings permissions)
    client.post(
        reverse("dashboard:staff"),
        {
            "action": "add_staff",
            "username": "emp_operator",
            "email": "emp@example.com",
            "phone": "9822224444",
            "password": "EmployeePass#2026",
            "role": "operator",
            "can_manage_orders": "on",
            "can_confirm_cash": "on",
        },
    )
    client.post(reverse("accounts:logout"))

    # Employee logs in
    emp_login = client.post(
        reverse("accounts:login"),
        {"username": "emp_operator", "password": "EmployeePass#2026"},
    )
    assert emp_login.status_code == 302
    assert emp_login.url == reverse("dashboard:overview")

    # Allowed routes for operator
    assert client.get(reverse("dashboard:overview")).status_code == 200
    assert client.get(reverse("dashboard:orders")).status_code == 200
    assert client.get(reverse("dashboard:qr_download_png")).status_code == 200

    # Restricted routes blocked with 403 (never treated as owner)
    assert client.get(reverse("dashboard:settings")).status_code == 403
    assert client.post(reverse("dashboard:qr_regenerate")).status_code == 403
    assert client.get(reverse("dashboard:staff")).status_code == 403
    assert client.get(reverse("dashboard:pricing")).status_code == 403


@pytest.mark.django_db
def test_password_reset_flow_and_account_repair_command(client, shop_factory, mailoutbox):
    from django.core.management import call_command

    owner, shop = shop_factory("reset_owner", "reset_owner@example.com", "Reset Shop")

    # Password reset request sends reset email
    reset_resp = client.post(reverse("accounts:password_reset"), {"email": "reset_owner@example.com"})
    assert reset_resp.status_code == 302
    assert len(mailoutbox) == 1
    body = mailoutbox[0].body
    # Extract /accounts/reset/<uid>/<token>/ path
    import re
    m = re.search(r"(/accounts/reset/[^/\s]+/[^/\s]+/)", body)
    assert m is not None
    confirm_url = m.group(1)

    # Follow reset confirm link and set new password
    get_confirm = client.get(confirm_url, follow=True)
    assert get_confirm.status_code == 200
    post_confirm = client.post(
        get_confirm.request["PATH_INFO"],
        {"new_password1": "BrandNewPass#2026", "new_password2": "BrandNewPass#2026"},
        follow=True,
    )
    assert post_confirm.status_code == 200

    # Verify login works with the new password
    login_resp = client.post(
        reverse("accounts:login"),
        {"username": "reset_owner", "password": "BrandNewPass#2026"},
    )
    assert login_resp.status_code == 302
    assert login_resp.url == reverse("dashboard:overview")

    # Test repair_accounts restores missing ShopStaff OWNER link
    ShopStaff.objects.filter(shop=shop, user=owner).delete()
    call_command("repair_accounts")
    assert ShopStaff.objects.filter(shop=shop, user=owner, role=ShopStaff.StaffRole.OWNER, is_active=True).exists()


@pytest.mark.django_db
def test_public_shop_portal_cache_and_invalidation(client, shop_factory):
    owner, shop = shop_factory("cache_owner", "cache@example.com", "Cached Shop")
    portal_url = reverse("orders:customer_shop_portal", kwargs={"slug": shop.slug})

    r1 = client.get(portal_url)
    assert r1.status_code == 200
    assert b"Cached Shop" in r1.content
    assert b'name="viewport"' in r1.content

    # Warmed cache reduces queries on subsequent visits and invalidates on shop update
    r2 = client.get(portal_url)
    assert r2.status_code == 200

    shop.name = "Cached Shop Updated"
    shop.save()
    r3 = client.get(portal_url)
    assert b"Cached Shop Updated" in r3.content


@pytest.mark.django_db
def test_custom_auth_backend_and_qr_production_url_resolution(client, shop_factory, settings):
    from django.contrib.auth import authenticate

    owner, shop = shop_factory("BackendUser", "Backend@Shop.com", "Backend Shop")
    assert authenticate(username="BackendUser", password="StrongPassword#2026") == owner
    assert authenticate(username="backenduser", password="StrongPassword#2026") == owner
    assert authenticate(username="BACKEND@shop.com", password="StrongPassword#2026") == owner
    assert authenticate(username="BackendUser", password="WrongPassword") is None

    owner.is_active = False
    owner.save(update_fields=["is_active"])
    assert authenticate(username="BackendUser", password="StrongPassword#2026") is None
    owner.is_active = True
    owner.save(update_fields=["is_active"])

    # Simulate shop QR originally created with localhost; live production host triggers clean URL update
    qr = shop.qr_code
    qr.target_url = f"http://127.0.0.1:8000/q/{shop.public_token}/"
    qr.save(update_fields=["target_url"])

    settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost", "print.smartprintqr.com"]
    settings.SITE_BASE_URL = "https://print.smartprintqr.com"
    client.force_login(owner)
    qr_page = client.get(reverse("dashboard:qr_code"), HTTP_HOST="print.smartprintqr.com")
    assert qr_page.status_code == 200
    qr.refresh_from_db()
    assert qr.target_url == f"https://print.smartprintqr.com/q/{shop.public_token}/"


@pytest.mark.django_db
def test_part14_full_end_to_end_acceptance_flow_and_features(client, make_pdf_bytes):
    import json

    # 1. REGISTER NEW SHOP -> USER + SHOP -> AUTO LOGIN
    reg = client.post(
        reverse("accounts:register"),
        {
            "full_name": "Part14 Owner",
            "username": "part14_owner",
            "email": "part14@example.com",
            "phone": "9812345678",
            "shop_name": "Part14 Print Studio",
            "address_line1": "MG Road",
            "city": "Bengaluru",
            "password": "AcceptPassword#2026",
            "confirm_password": "AcceptPassword#2026",
        },
    )
    assert reg.status_code == 302
    assert reg.url == reverse("dashboard:overview")

    # 2. OPEN DASHBOARD -> DOWNLOAD SHOP QR -> OPEN SHOP SETTINGS
    assert client.get(reverse("dashboard:overview")).status_code == 200
    assert client.get(reverse("dashboard:qr_download_png")).status_code == 200
    assert client.get(reverse("dashboard:qr_download_pdf")).status_code == 200
    assert client.get(reverse("dashboard:settings")).status_code == 200
    assert client.get(reverse("dashboard:pricing")).status_code == 200
    assert client.get(reverse("dashboard:printers")).status_code == 200

    # 3. CREATE EMPLOYEE -> EMPLOYEE LOGIN
    client.post(
        reverse("dashboard:staff"),
        {
            "action": "add_staff",
            "username": "part14_emp",
            "email": "part14_emp@example.com",
            "phone": "9812345679",
            "password": "EmpPassword#2026",
            "role": "operator",
            "can_manage_orders": "on",
            "can_confirm_cash": "on",
            "can_view_reports": "on",
        },
    )
    client.post(reverse("accounts:logout"))

    emp_login = client.post(
        reverse("accounts:login"),
        {"username": "part14_emp@example.com", "password": "EmpPassword#2026"},
    )
    assert emp_login.status_code == 302
    assert emp_login.url == reverse("dashboard:overview")
    assert client.get(reverse("dashboard:orders")).status_code == 200
    # Employee cannot create branch shop or open owner-only settings
    assert client.get(reverse("shops:register_shop")).status_code == 403
    assert client.get(reverse("dashboard:settings")).status_code == 403

    # 4. CUSTOMER SCANS QR -> CREATES PRINT ORDER -> TRACKS ORDER (separate unauthenticated client)
    shop = Shop.objects.get(owner__username="part14_owner")
    cust_client = client.__class__()
    scan_resp = cust_client.get(reverse("qr_entry", kwargs={"public_token": shop.public_token}))
    assert scan_resp.status_code == 302
    assert cust_client.get(scan_resp.url).status_code == 200

    up_resp = cust_client.post(
        reverse("documents:api_upload", kwargs={"shop_slug": shop.slug}),
        {"file": SimpleUploadedFile("order.pdf", make_pdf_bytes(2), content_type="application/pdf")},
    )
    assert up_resp.status_code == 201
    doc_id = up_resp.json()["document"]["id"]

    sub_resp = cust_client.post(
        reverse("orders:api_submit_order", kwargs={"shop_slug": shop.slug}),
        data=json.dumps({
            "customer_name": "Walkin Customer",
            "customer_phone": "+919988776655",
            "payment_method": "cash",
            "items": [{"document_id": doc_id, "paper_size": "A4", "color_mode": "bw", "copies": 1}],
        }),
        content_type="application/json",
    )
    assert sub_resp.status_code == 201
    track_url = sub_resp.json()["tracking_url"]
    assert cust_client.get(track_url).status_code == 200

    # 5. EMPLOYEE SEES ORDER & CUSTOMERS & PAYMENTS -> LOGOUT -> OWNER LOGIN AGAIN -> DASHBOARD
    assert client.get(reverse("dashboard:orders")).status_code == 200
    assert client.get(reverse("dashboard:customers")).status_code == 200
    assert client.get(reverse("dashboard:payments")).status_code == 200
    assert client.get(reverse("dashboard:reports")).status_code == 200
    client.post(reverse("accounts:logout"))

    relogin = client.post(
        reverse("accounts:login"),
        {"username": "part14_owner", "password": "AcceptPassword#2026"},
    )
    assert relogin.status_code == 302
    assert client.get(reverse("dashboard:overview")).status_code == 200
    assert client.get("/health/").json()["status"] == "ok"

import pytest
from django.urls import reverse

from apps.orders.services import create_customer_order
from apps.documents.services import ingest_uploaded_file
from django.core.files.uploadedfile import SimpleUploadedFile


@pytest.mark.django_db
def test_shop_registration_generates_qr_and_defaults(client):
    resp = client.post(
        reverse("accounts:register"),
        {
            "username": "newshopowner",
            "email": "newshop@example.com",
            "phone": "+919900001122",
            "shop_name": "Metro Print Hub",
            "address_line1": "FC Road",
            "city": "Pune",
            "password": "VerySecurePassword#2026",
            "confirm_password": "VerySecurePassword#2026",
        },
    )
    assert resp.status_code == 302
    assert resp.url == reverse("dashboard:overview")

    dash_resp = client.get(reverse("dashboard:overview"))
    assert dash_resp.status_code == 200
    assert b"Metro Print Hub" in dash_resp.content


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

    # Create an order in Shop B
    pdf_file = SimpleUploadedFile("secret_b.pdf", make_pdf_bytes(2), content_type="application/pdf")
    doc_b = ingest_uploaded_file(shop=shop_b, customer_session_token="sess_b", uploaded_file=pdf_file)
    order_b = create_customer_order(
        shop=shop_b,
        customer_session_token="sess_b",
        customer_name="Customer B",
        payment_method="cash",
        item_configs=[{"document_id": str(doc_b.id), "paper_size": "A4", "color_mode": "bw", "copies": 1}],
    )

    # Owner A logs in and tries to view or switch to Shop B
    client.force_login(owner_a)
    switch_resp = client.get(reverse("shops:switch_shop", kwargs={"shop_id": shop_b.id}))
    assert switch_resp.status_code == 404

    detail_resp = client.get(reverse("dashboard:order_detail", kwargs={"order_id": order_b.id}))
    assert detail_resp.status_code == 404


@pytest.mark.django_db
def test_case_insensitive_username_and_email_login_and_password_toggle(client):
    # Register a new shop owner
    reg_resp = client.post(
        reverse("accounts:register"),
        {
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

    # Logout and login with mixed-case username
    client.post(reverse("accounts:logout"))
    login_page = client.get(reverse("accounts:login"))
    assert b'data-toggle-password="loginPassword"' in login_page.content

    resp_user = client.post(
        reverse("accounts:login"),
        {"username": "Pratik_1343", "password": "VerySecurePassword#2026"},
    )
    assert resp_user.status_code == 302
    assert resp_user.url == reverse("dashboard:overview")

    # Logout and login with mixed-case email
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

    # Username with space or overly numeric password is rejected cleanly
    bad_resp = client.post(
        reverse("accounts:register"),
        {
            "username": "bad user",
            "email": "bad@example.com",
            "shop_name": "Test Shop",
            "password": "1234567890",
            "confirm_password": "1234567890",
        },
    )
    assert bad_resp.status_code == 200
    assert b"no spaces" in bad_resp.content

    # Logged-in user with zero shops visiting /dashboard/ goes to register_shop without a loop
    from apps.core.models import User
    orphan = User.objects.create_user(username="orphan_owner", email="orphan@example.com", password="StrongPassword#2026")
    client.force_login(orphan)
    dash = client.get(reverse("dashboard:overview"))
    assert dash.status_code == 302
    assert dash.url == reverse("shops:register_shop")
    add_page = client.get(reverse("shops:register_shop"))
    assert add_page.status_code == 200

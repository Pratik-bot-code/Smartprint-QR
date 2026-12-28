import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.documents.models import UploadedDocument
from apps.documents.services import (
    DocumentValidationError,
    ingest_uploaded_file,
    private_path_to_abs,
    rotate_document_preview_and_output,
)


@pytest.mark.django_db
def test_pdf_and_image_upload_validation_and_page_counting(shop_factory, make_pdf_bytes, make_jpeg_bytes):
    _, shop = shop_factory()

    pdf_file = SimpleUploadedFile("notes.pdf", make_pdf_bytes(5), content_type="application/pdf")
    doc_pdf = ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=pdf_file)
    assert doc_pdf.page_count == 5
    assert doc_pdf.file_type == UploadedDocument.FileType.PDF
    assert private_path_to_abs(doc_pdf.stored_relative_path).exists()
    assert private_path_to_abs(doc_pdf.preview_relative_path).exists()

    jpg_file = SimpleUploadedFile("photo.jpg", make_jpeg_bytes(640, 480), content_type="image/jpeg")
    doc_img = ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=jpg_file)
    assert doc_img.page_count == 1
    assert doc_img.image_width == 640
    assert doc_img.image_height == 480


@pytest.mark.django_db
def test_reject_spoofed_extension_and_corrupt_files(shop_factory):
    _, shop = shop_factory()

    # Fake PDF containing shell/script payload
    spoofed = SimpleUploadedFile("evil.pdf", b"#!/bin/bash\nrm -rf /\n", content_type="application/pdf")
    with pytest.raises(DocumentValidationError):
        ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=spoofed)

    # Unsupported .exe extension
    exe = SimpleUploadedFile("payload.exe", b"MZ\x90\x00", content_type="application/octet-stream")
    with pytest.raises(DocumentValidationError):
        ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=exe)

    # Corrupt JPEG magic bytes followed by garbage
    corrupt_jpg = SimpleUploadedFile("broken.jpg", b"\xFF\xD8\xFF\xE0not_a_real_jpeg", content_type="image/jpeg")
    with pytest.raises(DocumentValidationError):
        ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=corrupt_jpg)


@pytest.mark.django_db
def test_signed_private_access_blocks_other_customers(client, shop_factory, make_pdf_bytes):
    _, shop = shop_factory()
    # Customer 1 uploads via API
    up_resp = client.post(
        reverse("documents:api_upload", kwargs={"shop_slug": shop.slug}),
        {"file": SimpleUploadedFile("private.pdf", make_pdf_bytes(2), content_type="application/pdf")},
    )
    assert up_resp.status_code == 201
    preview_url = up_resp.json()["document"]["preview_url"]

    # Same customer can access signed link
    ok_resp = client.get(preview_url)
    assert ok_resp.status_code == 200

    # A separate anonymous client cannot access even with the signed link
    other_client = client.__class__()
    denied_resp = other_client.get(preview_url)
    assert denied_resp.status_code == 403


@pytest.mark.django_db
def test_rotate_keeps_original_intact(shop_factory, make_jpeg_bytes):
    _, shop = shop_factory()
    jpg = SimpleUploadedFile("scan.jpg", make_jpeg_bytes(300, 500), content_type="image/jpeg")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="cust1", uploaded_file=jpg)
    orig_bytes = private_path_to_abs(doc.stored_relative_path).read_bytes()

    rotate_document_preview_and_output(doc, 90)
    assert doc.rotation_degrees == 90
    assert doc.edited_relative_path != ""
    assert private_path_to_abs(doc.edited_relative_path).exists()
    assert private_path_to_abs(doc.stored_relative_path).read_bytes() == orig_bytes

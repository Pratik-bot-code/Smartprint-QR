import pytest
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.documents.photo_studio import create_id_card_print_sheet, process_photo_studio_edit
from apps.documents.services import ingest_uploaded_file, private_path_to_abs


@pytest.mark.django_db
def test_passport_photo_sheet_and_id_card_layout_preserve_original(shop_factory, make_jpeg_bytes, make_png_bytes):
    _, shop = shop_factory()
    photo_file = SimpleUploadedFile("portrait.jpg", make_jpeg_bytes(600, 800, color=(40, 80, 140)), content_type="image/jpeg")
    doc = ingest_uploaded_file(shop=shop, customer_session_token="cust_photo", uploaded_file=photo_file)
    orig_bytes = private_path_to_abs(doc.stored_relative_path).read_bytes()

    edited = process_photo_studio_edit(
        doc,
        preset_code="india_passport",
        sheet_layout="sheet_4x6",
        copies_on_sheet=8,
        brightness=1.1,
        contrast=1.05,
        bg_color="white",
    )
    assert edited.is_passport_or_photo_edit is True
    assert edited.edit_metadata["placed_count"] == 8
    out_path = private_path_to_abs(edited.edited_relative_path)
    assert out_path.exists()
    with Image.open(out_path) as out_img:
        assert out_img.size == (1800, 1200)  # 4x6 @ 300 DPI (auto-oriented for 8 passport photos)

    # Original file remains completely untouched
    assert private_path_to_abs(doc.stored_relative_path).read_bytes() == orig_bytes

    # Aadhaar / PAN CR80 card sheet utility
    front = ingest_uploaded_file(
        shop=shop,
        customer_session_token="cust_photo",
        uploaded_file=SimpleUploadedFile("id_front.png", make_png_bytes(900, 560), content_type="image/png"),
    )
    back = ingest_uploaded_file(
        shop=shop,
        customer_session_token="cust_photo",
        uploaded_file=SimpleUploadedFile("id_back.png", make_png_bytes(900, 560), content_type="image/png"),
    )
    card_sheet = create_id_card_print_sheet(front, back_doc=back, sheet_layout="sheet_a4")
    assert card_sheet.edit_metadata["tool"] == "id_card_layout"
    assert card_sheet.edit_metadata["has_back"] is True
    with Image.open(private_path_to_abs(card_sheet.edited_relative_path)) as sheet_img:
        assert sheet_img.size == (2480, 3508)

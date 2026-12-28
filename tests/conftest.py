import io
import pytest
from PIL import Image
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4

from apps.core.models import User
from apps.shops.models import Shop
from apps.shops.services import ensure_shop_defaults


@pytest.fixture(autouse=True)
def isolated_private_media(tmp_path, settings):
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private_media"
    settings.PRIVATE_MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    return settings.PRIVATE_MEDIA_ROOT


@pytest.fixture
def make_pdf_bytes():
    def _factory(pages: int = 3) -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        for i in range(1, pages + 1):
            c.setFont("Helvetica-Bold", 18)
            c.drawString(72, 750, f"SmartPrint QR Test Page {i} of {pages}")
            c.showPage()
        c.save()
        return buf.getvalue()
    return _factory


@pytest.fixture
def make_jpeg_bytes():
    def _factory(width: int = 400, height: int = 500, color=(30, 120, 220)) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", (width, height), color)
        img.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    return _factory


@pytest.fixture
def make_png_bytes():
    def _factory(width: int = 350, height: int = 450, color=(200, 220, 240)) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", (width, height), color)
        img.save(buf, format="PNG")
        return buf.getvalue()
    return _factory


@pytest.fixture
def shop_factory(db):
    def _create(username="owner1", email="owner1@example.com", shop_name="Alpha Print Shop"):
        user = User.objects.create_user(
            username=username,
            email=email,
            password="StrongPassword#2026",
            role=User.Role.SHOP_OWNER,
        )
        shop = Shop.objects.create(
            owner=user,
            name=shop_name,
            city="Pune",
            contact_email=email,
        )
        ensure_shop_defaults(shop)
        return user, shop
    return _create

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import uuid

import pymupdf as fitz
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from apps.documents.models import UploadedDocument
from apps.documents.services import (
    DocumentValidationError,
    private_path_to_abs,
)

DPI = 300
MM_TO_PX = DPI / 25.4


@dataclass(frozen=True)
class PhotoPreset:
    code: str
    label: str
    width_mm: float
    height_mm: float

    @property
    def size_px(self) -> tuple[int, int]:
        return (int(round(self.width_mm * MM_TO_PX)), int(round(self.height_mm * MM_TO_PX)))


PASSPORT_PRESETS: dict[str, PhotoPreset] = {
    "india_passport": PhotoPreset("india_passport", "Indian Passport / Visa (35 x 45 mm)", 35.0, 45.0),
    "us_visa": PhotoPreset("us_visa", "US / OCI Square (51 x 51 mm)", 51.0, 51.0),
    "stamp": PhotoPreset("stamp", "Stamp Size (25 x 30 mm)", 25.0, 30.0),
    "postcard_4x6": PhotoPreset("postcard_4x6", "Standard 4 x 6 Photo", 101.6, 152.4),
}

SHEET_SIZES_PX: dict[str, tuple[int, int]] = {
    "sheet_4x6": (1200, 1800),   # 4x6 in @ 300 DPI
    "sheet_a4": (2480, 3508),    # A4 @ 300 DPI
}

BG_COLORS: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "off_white": (246, 247, 249),
    "light_blue": (214, 232, 248),
}


def _load_source_image(document: UploadedDocument, page_number: int = 1) -> Image.Image:
    orig_abs = private_path_to_abs(document.stored_relative_path)
    if document.file_type == UploadedDocument.FileType.PDF:
        with fitz.open(str(orig_abs)) as pdf:
            idx = max(0, min(page_number - 1, pdf.page_count - 1))
            pix = pdf[idx].get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), alpha=False)
            return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    with Image.open(orig_abs) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def replace_studio_background(img: Image.Image, bg_key: str, tolerance: float = 42.0) -> Image.Image:
    """
    Replace relatively uniform studio/wall backgrounds using border-sampled color distance
    with smooth alpha feathering so edges remain natural.
    """
    if bg_key not in BG_COLORS:
        return img
    target_rgb = np.array(BG_COLORS[bg_key], dtype=np.float32)
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = arr.shape

    # Sample top, left, right border strips (excluding lower center torso)
    top_strip = arr[: max(4, h // 18), :, :].reshape(-1, 3)
    left_strip = arr[: h // 2, : max(4, w // 18), :].reshape(-1, 3)
    right_strip = arr[: h // 2, -max(4, w // 18) :, :].reshape(-1, 3)
    border_pixels = np.concatenate([top_strip, left_strip, right_strip], axis=0)
    bg_median = np.median(border_pixels, axis=0)

    dist = np.linalg.norm(arr - bg_median, axis=2)
    # Soft matte: 0 = foreground, 1 = background
    low = tolerance * 0.7
    high = tolerance * 1.35
    alpha_bg = np.clip((high - dist) / max(1.0, (high - low)), 0.0, 1.0)

    # Protect center-lower subject area from accidental bleed if shirt matches wall
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = w * 0.5, h * 0.58
    ellip = ((xx - cx) / (w * 0.28)) ** 2 + ((yy - cy) / (h * 0.34)) ** 2
    alpha_bg = np.where(ellip < 1.0, alpha_bg * 0.15, alpha_bg)

    mask_img = Image.fromarray((alpha_bg * 255).astype(np.uint8), mode="L").filter(
        ImageFilter.GaussianBlur(radius=1.2)
    )
    matte = np.asarray(mask_img, dtype=np.float32)[..., None] / 255.0
    blended = arr * (1.0 - matte) + target_rgb * matte
    return Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), mode="RGB")


def apply_scan_enhance(img: Image.Image) -> Image.Image:
    """Clean document-scan style enhancement (high contrast, brightened paper)."""
    gray = ImageOps.grayscale(img)
    auto = ImageOps.autocontrast(gray, cutoff=2)
    enhanced = ImageEnhance.Contrast(auto).enhance(1.35)
    enhanced = ImageEnhance.Sharpness(enhanced).enhance(1.4)
    return enhanced.convert("RGB")


def _tile_photos_on_sheet(
    photo: Image.Image,
    sheet_size: tuple[int, int],
    max_copies: int | None = None,
    margin_px: int = 30,
    gap_px: int = 18,
) -> tuple[Image.Image, int]:
    sw, sh = sheet_size
    pw, ph = photo.size

    def _grid_dims(w: int, h: int) -> tuple[int, int]:
        c = max(1, (w - 2 * margin_px + gap_px) // (pw + gap_px))
        r = max(1, (h - 2 * margin_px + gap_px) // (ph + gap_px))
        return c, r

    cols_p, rows_p = _grid_dims(sw, sh)
    cols_l, rows_l = _grid_dims(sh, sw)
    if (cols_l * rows_l) > (cols_p * rows_p):
        sw, sh = sh, sw
        cols, rows = cols_l, rows_l
    else:
        cols, rows = cols_p, rows_p

    sheet = Image.new("RGB", (sw, sh), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)

    total_slots = cols * rows
    count_to_draw = min(total_slots, max_copies) if max_copies else total_slots

    grid_w = cols * pw + (cols - 1) * gap_px
    grid_h = rows * ph + (rows - 1) * gap_px
    start_x = (sw - grid_w) // 2
    start_y = (sh - grid_h) // 2

    placed = 0
    for r in range(rows):
        for c in range(cols):
            if placed >= count_to_draw:
                break
            x = start_x + c * (pw + gap_px)
            y = start_y + r * (ph + gap_px)
            sheet.paste(photo, (x, y))
            # Subtle light-grey cut border
            draw.rectangle([x, y, x + pw - 1, y + ph - 1], outline=(210, 215, 224), width=1)
            placed += 1
    return sheet, placed


def process_photo_studio_edit(
    document: UploadedDocument,
    *,
    preset_code: str = "india_passport",
    custom_width_mm: float | None = None,
    custom_height_mm: float | None = None,
    sheet_layout: str = "sheet_4x6",
    copies_on_sheet: int | None = None,
    crop_box: tuple[float, float, float, float] | None = None,
    rotation_degrees: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    bg_color: str = "none",
    scan_enhance: bool = False,
) -> UploadedDocument:
    """
    Create a print-ready edited output (passport photo, sheet, or scan-enhanced image)
    while keeping the original uploaded file completely untouched.
    """
    if document.status == UploadedDocument.Status.DELETED:
        raise DocumentValidationError("Document has been deleted and cannot be edited.")

    img = _load_source_image(document)

    if rotation_degrees in {90, 180, 270}:
        img = img.rotate(-rotation_degrees, expand=True)

    # Normalized crop box (x, y, w, h) in 0..1
    if crop_box:
        cx, cy, cw, ch = crop_box
        iw, ih = img.size
        left = max(0, min(iw - 2, int(round(cx * iw))))
        top = max(0, min(ih - 2, int(round(cy * ih))))
        right = max(left + 2, min(iw, int(round((cx + cw) * iw))))
        bottom = max(top + 2, min(ih, int(round((cy + ch) * ih))))
        img = img.crop((left, top, right, bottom))

    # Adjustments
    brightness = max(0.5, min(1.8, float(brightness)))
    contrast = max(0.5, min(1.8, float(contrast)))
    if abs(brightness - 1.0) > 0.01:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if abs(contrast - 1.0) > 0.01:
        img = ImageEnhance.Contrast(img).enhance(contrast)

    if bg_color and bg_color != "none":
        img = replace_studio_background(img, bg_color)

    if scan_enhance:
        img = apply_scan_enhance(img)

    # Determine target photo dimensions
    if preset_code == "custom" and custom_width_mm and custom_height_mm:
        w_mm = max(15.0, min(300.0, float(custom_width_mm)))
        h_mm = max(15.0, min(420.0, float(custom_height_mm)))
        target_size = (int(round(w_mm * MM_TO_PX)), int(round(h_mm * MM_TO_PX)))
    elif preset_code in PASSPORT_PRESETS:
        target_size = PASSPORT_PRESETS[preset_code].size_px
    elif preset_code == "document_original":
        target_size = img.size
    else:
        raise DocumentValidationError(f"Unknown photo preset '{preset_code}'.")

    if preset_code != "document_original":
        fitted = ImageOps.fit(img, target_size, method=Image.Resampling.LANCZOS)
    else:
        fitted = img

    placed_count = 1
    if sheet_layout in SHEET_SIZES_PX:
        output_img, placed_count = _tile_photos_on_sheet(
            fitted,
            SHEET_SIZES_PX[sheet_layout],
            max_copies=copies_on_sheet,
        )
    elif sheet_layout == "single":
        output_img = fitted
    else:
        raise DocumentValidationError(f"Unsupported sheet layout '{sheet_layout}'.")

    shop_rel_dir = Path("shops") / str(document.shop_id)
    edit_id = uuid.uuid4().hex[:8]
    edited_rel = (shop_rel_dir / "edited" / f"{document.id}_studio_{edit_id}.jpg").as_posix()
    edited_abs = private_path_to_abs(edited_rel)
    edited_abs.parent.mkdir(parents=True, exist_ok=True)
    output_img.save(edited_abs, format="JPEG", quality=95, dpi=(DPI, DPI))

    prev_abs = private_path_to_abs(document.preview_relative_path)
    thumb = output_img.copy()
    thumb.thumbnail((800, 800))
    thumb.save(prev_abs, format="JPEG", quality=85)

    document.edited_relative_path = edited_rel
    document.is_passport_or_photo_edit = True
    document.image_width, document.image_height = output_img.size
    document.edit_metadata = {
        "preset_code": preset_code,
        "sheet_layout": sheet_layout,
        "placed_count": placed_count,
        "brightness": brightness,
        "contrast": contrast,
        "bg_color": bg_color,
        "scan_enhance": scan_enhance,
        "rotation_degrees": rotation_degrees,
    }
    document.save(
        update_fields=[
            "edited_relative_path",
            "is_passport_or_photo_edit",
            "image_width",
            "image_height",
            "edit_metadata",
            "updated_at",
        ]
    )
    return document


def create_id_card_print_sheet(
    front_doc: UploadedDocument,
    *,
    back_doc: UploadedDocument | None = None,
    sheet_layout: str = "sheet_a4",
) -> UploadedDocument:
    """
    Arrange customer-uploaded identity card images (e.g. Aadhaar / PAN) at true CR80
    physical proportions (85.6 x 54.0 mm) on a printable sheet without altering any text or data.
    """
    card_w = int(round(85.6 * MM_TO_PX))
    card_h = int(round(54.0 * MM_TO_PX))
    sheet_size = SHEET_SIZES_PX.get(sheet_layout, SHEET_SIZES_PX["sheet_a4"])
    sw, sh = sheet_size
    sheet = Image.new("RGB", (sw, sh), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)

    def _fit_card(doc: UploadedDocument) -> Image.Image:
        src = _load_source_image(doc)
        # Preserve full content & proportions inside CR80 frame (no cropping)
        return ImageOps.contain(src, (card_w, card_h), method=Image.Resampling.LANCZOS)

    front_img = _fit_card(front_doc)
    fx = (sw - front_img.width) // 2
    fy = max(120, sh // 6)
    sheet.paste(front_img, (fx, fy))
    draw.rectangle([fx - 2, fy - 2, fx + front_img.width + 1, fy + front_img.height + 1], outline=(203, 213, 225), width=2)

    if back_doc is not None:
        back_img = _fit_card(back_doc)
        bx = (sw - back_img.width) // 2
        by = fy + front_img.height + 90
        sheet.paste(back_img, (bx, by))
        draw.rectangle([bx - 2, by - 2, bx + back_img.width + 1, by + back_img.height + 1], outline=(203, 213, 225), width=2)

    shop_rel_dir = Path("shops") / str(front_doc.shop_id)
    edit_id = uuid.uuid4().hex[:8]
    edited_rel = (shop_rel_dir / "edited" / f"{front_doc.id}_id_layout_{edit_id}.jpg").as_posix()
    edited_abs = private_path_to_abs(edited_rel)
    edited_abs.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(edited_abs, format="JPEG", quality=95, dpi=(DPI, DPI))

    prev_abs = private_path_to_abs(front_doc.preview_relative_path)
    thumb = sheet.copy()
    thumb.thumbnail((800, 800))
    thumb.save(prev_abs, format="JPEG", quality=85)

    front_doc.edited_relative_path = edited_rel
    front_doc.is_passport_or_photo_edit = True
    front_doc.edit_metadata = {
        "tool": "id_card_layout",
        "sheet_layout": sheet_layout,
        "has_back": back_doc is not None,
    }
    front_doc.save(
        update_fields=[
            "edited_relative_path",
            "is_passport_or_photo_edit",
            "edit_metadata",
            "updated_at",
        ]
    )
    return front_doc

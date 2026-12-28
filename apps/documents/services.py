from __future__ import annotations

from datetime import timedelta
import hashlib
import os
from pathlib import Path
import re
import uuid

from django.conf import settings
from django.core import signing
from django.utils import timezone
import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.documents.models import DocumentPage, UploadedDocument
from apps.shops.models import Shop


ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
DOC_SIGNER = signing.TimestampSigner(salt="smartprint-private-doc-access")


class DocumentValidationError(ValueError):
    """Raised when an uploaded file fails security, magic-byte, size, or parser checks."""


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "document")
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    return (cleaned or "document")[:200]


def private_path_to_abs(relative_path: str) -> Path:
    root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    target = (root / relative_path).resolve()
    if root not in target.parents and target != root:
        raise PermissionError("Attempted path traversal outside PRIVATE_MEDIA_ROOT.")
    return target


def sign_document_access(document_id: str, variant: str = "preview") -> str:
    payload = f"{document_id}:{variant}"
    return DOC_SIGNER.sign(payload)


def verify_document_access(token: str, max_age: int | None = None) -> tuple[str, str]:
    ttl = max_age if max_age is not None else getattr(settings, "DOCUMENT_LINK_TTL_SECONDS", 600)
    raw = DOC_SIGNER.unsign(token, max_age=ttl)
    doc_id, variant = raw.split(":", 1)
    return doc_id, variant


def _detect_magic_type(header_bytes: bytes, ext: str) -> tuple[str, str]:
    if ext == ".pdf":
        if b"%PDF-" not in header_bytes[:1024]:
            raise DocumentValidationError("File header does not match a valid PDF document.")
        return UploadedDocument.FileType.PDF, "application/pdf"
    if ext in {".jpg", ".jpeg"}:
        if not header_bytes.startswith(b"\xFF\xD8\xFF"):
            raise DocumentValidationError("File header does not match a valid JPEG image.")
        return UploadedDocument.FileType.JPG, "image/jpeg"
    if ext == ".png":
        if not header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise DocumentValidationError("File header does not match a valid PNG image.")
        return UploadedDocument.FileType.PNG, "image/png"
    raise DocumentValidationError("Unsupported file extension. Allowed: PDF, JPG, JPEG, PNG.")


def ingest_uploaded_file(
    *,
    shop: Shop,
    customer_session_token: str,
    uploaded_file,
) -> UploadedDocument:
    """Validate, store privately, inspect pages/dimensions, and generate preview thumbnail."""
    original_name = sanitize_filename(getattr(uploaded_file, "name", "upload"))
    _, ext = os.path.splitext(original_name.lower())
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            f"Unsupported file type '{ext or 'unknown'}'. Please upload PDF, JPG, JPEG, or PNG."
        )

    shop_settings = getattr(shop, "settings", None)
    max_mb = shop_settings.max_upload_file_size_mb if shop_settings else settings.MAX_UPLOAD_FILE_SIZE_MB
    max_bytes = min(max_mb * 1024 * 1024, settings.MAX_UPLOAD_FILE_SIZE_BYTES)
    file_size = getattr(uploaded_file, "size", 0) or 0
    if file_size <= 0:
        raise DocumentValidationError("Uploaded file is empty.")
    if file_size > max_bytes:
        raise DocumentValidationError(f"File exceeds maximum allowed size of {max_mb} MB.")

    # Read bytes once safely (bounded by max_bytes)
    uploaded_file.seek(0)
    raw_bytes = uploaded_file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise DocumentValidationError(f"File exceeds maximum allowed size of {max_mb} MB.")

    file_type, mime_type = _detect_magic_type(raw_bytes[:2048], ext)
    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()

    doc_uuid = uuid.uuid4()
    shop_rel_dir = Path("shops") / str(shop.id)
    orig_rel = (shop_rel_dir / "originals" / f"{doc_uuid}{ext}").as_posix()
    prev_rel = (shop_rel_dir / "previews" / f"{doc_uuid}.jpg").as_posix()

    orig_abs = private_path_to_abs(orig_rel)
    prev_abs = private_path_to_abs(prev_rel)
    orig_abs.parent.mkdir(parents=True, exist_ok=True)
    prev_abs.parent.mkdir(parents=True, exist_ok=True)

    page_count = 1
    image_width = None
    image_height = None
    page_records: list[tuple[int, float, float]] = []

    if file_type == UploadedDocument.FileType.PDF:
        try:
            pdf = fitz.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise DocumentValidationError("Corrupted or unreadable PDF file.") from exc
        try:
            if pdf.is_encrypted:
                raise DocumentValidationError(
                    "Password-protected PDFs cannot be processed automatically. Please remove the password and re-upload."
                )
            page_count = pdf.page_count
            if page_count < 1:
                raise DocumentValidationError("PDF contains zero pages.")
            for i in range(page_count):
                rect = pdf[i].rect
                page_records.append((i + 1, float(rect.width), float(rect.height)))
            # Render first page preview
            first_page = pdf[0]
            pix = first_page.get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False)
            pix.save(str(prev_abs))
        finally:
            pdf.close()
        orig_abs.write_bytes(raw_bytes)
    else:
        # Image validation with Pillow verify + EXIF orientation normalization
        import io

        try:
            with Image.open(io.BytesIO(raw_bytes)) as probe:
                probe.verify()
            with Image.open(io.BytesIO(raw_bytes)) as img:
                fmt = (img.format or "").upper()
                if fmt not in {"JPEG", "PNG"}:
                    raise DocumentValidationError("Invalid image format contents.")
                img = ImageOps.exif_transpose(img)
                image_width, image_height = img.size
                if image_width < 10 or image_height < 10:
                    raise DocumentValidationError("Image dimensions are too small to print.")
                # Save clean normalized original (preserving original format)
                save_fmt = "JPEG" if file_type == UploadedDocument.FileType.JPG else "PNG"
                if save_fmt == "JPEG" and img.mode not in {"RGB", "L"}:
                    img = img.convert("RGB")
                img.save(orig_abs, format=save_fmt, quality=95)
                # Preview thumbnail
                thumb = img.convert("RGB")
                thumb.thumbnail((800, 800))
                thumb.save(prev_abs, format="JPEG", quality=85)
        except DocumentValidationError:
            raise
        except (UnidentifiedImageError, OSError, SyntaxError) as exc:
            raise DocumentValidationError("Corrupted or invalid image file.") from exc

    retention_hours = (
        shop_settings.document_retention_hours
        if shop_settings
        else settings.DEFAULT_DOCUMENT_RETENTION_HOURS
    )
    expires_at = timezone.now() + timedelta(hours=retention_hours)

    document = UploadedDocument.objects.create(
        id=doc_uuid,
        shop=shop,
        customer_session_token=customer_session_token,
        original_filename=original_name,
        stored_relative_path=orig_rel,
        preview_relative_path=prev_rel,
        file_type=file_type,
        mime_type=mime_type,
        file_size_bytes=orig_abs.stat().st_size,
        sha256_hash=sha256_hash,
        page_count=page_count,
        image_width=image_width,
        image_height=image_height,
        status=UploadedDocument.Status.VALIDATED,
        expires_at=expires_at,
    )

    if page_records:
        DocumentPage.objects.bulk_create(
            [
                DocumentPage(document=document, page_number=num, width_pt=w, height_pt=h)
                for num, w, h in page_records
            ]
        )

    return document


def rotate_document_preview_and_output(document: UploadedDocument, degrees: int) -> UploadedDocument:
    """Apply non-destructive rotation (0, 90, 180, 270) saving edited output separately."""
    if degrees not in {0, 90, 180, 270}:
        raise DocumentValidationError("Rotation must be 0, 90, 180, or 270 degrees.")

    new_rot = (document.rotation_degrees + degrees) % 360
    document.rotation_degrees = new_rot

    orig_abs = private_path_to_abs(document.stored_relative_path)
    shop_rel_dir = Path("shops") / str(document.shop_id)
    prev_abs = private_path_to_abs(document.preview_relative_path)

    if new_rot == 0:
        document.edited_relative_path = ""
        if document.file_type == UploadedDocument.FileType.PDF:
            with fitz.open(str(orig_abs)) as pdf:
                pdf[0].get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False).save(str(prev_abs))
        else:
            with Image.open(orig_abs) as img:
                thumb = img.convert("RGB")
                thumb.thumbnail((800, 800))
                thumb.save(prev_abs, format="JPEG", quality=85)
        document.save(update_fields=["rotation_degrees", "edited_relative_path", "updated_at"])
        return document

    ext = ".pdf" if document.file_type == UploadedDocument.FileType.PDF else (
        ".jpg" if document.file_type == UploadedDocument.FileType.JPG else ".png"
    )
    edited_rel = (shop_rel_dir / "edited" / f"{document.id}_rot{new_rot}{ext}").as_posix()
    edited_abs = private_path_to_abs(edited_rel)
    edited_abs.parent.mkdir(parents=True, exist_ok=True)

    if document.file_type == UploadedDocument.FileType.PDF:
        with fitz.open(str(orig_abs)) as pdf:
            for page in pdf:
                page.set_rotation((page.rotation + new_rot) % 360)
            pdf.save(str(edited_abs))
            pdf[0].get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False).save(str(prev_abs))
    else:
        with Image.open(orig_abs) as img:
            rotated = img.rotate(-new_rot, expand=True)
            save_fmt = "JPEG" if document.file_type == UploadedDocument.FileType.JPG else "PNG"
            if save_fmt == "JPEG" and rotated.mode not in {"RGB", "L"}:
                rotated = rotated.convert("RGB")
            rotated.save(edited_abs, format=save_fmt, quality=95)
            thumb = rotated.convert("RGB")
            thumb.thumbnail((800, 800))
            thumb.save(prev_abs, format="JPEG", quality=85)

    document.edited_relative_path = edited_rel
    document.save(update_fields=["rotation_degrees", "edited_relative_path", "updated_at"])
    return document


def delete_document_files(document: UploadedDocument) -> None:
    """Safely remove stored original, edited, and preview files from disk."""
    for rel in [document.stored_relative_path, document.edited_relative_path, document.preview_relative_path]:
        if rel:
            try:
                p = private_path_to_abs(rel)
                if p.exists():
                    p.unlink()
            except Exception:
                pass
    for page in document.pages.all():
        if page.preview_relative_path:
            try:
                p = private_path_to_abs(page.preview_relative_path)
                if p.exists():
                    p.unlink()
            except Exception:
                pass
    document.status = UploadedDocument.Status.DELETED
    document.deleted_at = timezone.now()
    document.save(update_fields=["status", "deleted_at", "updated_at"])

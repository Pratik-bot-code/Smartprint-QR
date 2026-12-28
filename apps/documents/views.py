from __future__ import annotations

import json
import mimetypes
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.security import generate_secure_token
from apps.documents.models import UploadedDocument
from apps.documents.photo_studio import create_id_card_print_sheet, process_photo_studio_edit
from apps.documents.services import (
    DocumentValidationError,
    delete_document_files,
    ingest_uploaded_file,
    private_path_to_abs,
    rotate_document_preview_and_output,
    sign_document_access,
    verify_document_access,
)
from apps.shops.models import Shop, ShopStaff


def get_or_create_customer_token(request) -> str:
    token = request.session.get("smartprint_customer_token")
    if not token:
        token = generate_secure_token(24)
        request.session["smartprint_customer_token"] = token
    return token


def build_signed_doc_url(request, doc: UploadedDocument, variant: str = "preview") -> str:
    token = sign_document_access(str(doc.id), variant=variant)
    return request.build_absolute_uri(reverse("documents:access", kwargs={"token": token}))


def _serialize_document(request, doc: UploadedDocument) -> dict:
    return {
        "id": str(doc.id),
        "original_filename": doc.original_filename,
        "file_type": doc.file_type,
        "file_size_bytes": doc.file_size_bytes,
        "page_count": doc.page_count,
        "image_width": doc.image_width,
        "image_height": doc.image_height,
        "rotation_degrees": doc.rotation_degrees,
        "is_passport_or_photo_edit": doc.is_passport_or_photo_edit,
        "edit_metadata": doc.edit_metadata,
        "preview_url": build_signed_doc_url(request, doc, variant="preview"),
    }


@require_POST
def upload_document_api(request, shop_slug: str):
    shop = get_object_or_404(Shop, slug=shop_slug, is_active=True)
    if not shop.is_accepting_orders:
        return JsonResponse({"error": "Shop is not accepting new uploads right now."}, status=400)

    uploaded_file = request.FILES.get("file")
    if uploaded_file is None:
        return JsonResponse({"error": "No file received."}, status=400)

    customer_token = get_or_create_customer_token(request)
    try:
        doc = ingest_uploaded_file(
            shop=shop,
            customer_session_token=customer_token,
            uploaded_file=uploaded_file,
        )
    except DocumentValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"document": _serialize_document(request, doc)}, status=201)


@require_POST
def rotate_document_api(request, doc_id):
    customer_token = get_or_create_customer_token(request)
    doc = get_object_or_404(
        UploadedDocument,
        id=doc_id,
        customer_session_token=customer_token,
        status=UploadedDocument.Status.VALIDATED,
    )
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
        degrees = int(body.get("degrees", 90))
        rotate_document_preview_and_output(doc, degrees)
    except (ValueError, DocumentValidationError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"document": _serialize_document(request, doc)})


@require_http_methods(["DELETE", "POST"])
def delete_document_api(request, doc_id):
    customer_token = get_or_create_customer_token(request)
    doc = get_object_or_404(
        UploadedDocument,
        id=doc_id,
        customer_session_token=customer_token,
    )
    if doc.status == UploadedDocument.Status.ATTACHED:
        return JsonResponse({"error": "Documents attached to a submitted order cannot be deleted."}, status=400)
    delete_document_files(doc)
    return JsonResponse({"deleted": True, "id": str(doc.id)})


@require_POST
def photo_studio_api(request, doc_id):
    customer_token = get_or_create_customer_token(request)
    doc = get_object_or_404(
        UploadedDocument,
        id=doc_id,
        customer_session_token=customer_token,
        status=UploadedDocument.Status.VALIDATED,
    )
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
        crop = body.get("crop_box")
        crop_tuple = None
        if isinstance(crop, list) and len(crop) == 4:
            crop_tuple = tuple(float(v) for v in crop)
        updated = process_photo_studio_edit(
            doc,
            preset_code=body.get("preset_code", "india_passport"),
            custom_width_mm=body.get("custom_width_mm"),
            custom_height_mm=body.get("custom_height_mm"),
            sheet_layout=body.get("sheet_layout", "sheet_4x6"),
            copies_on_sheet=body.get("copies_on_sheet"),
            crop_box=crop_tuple,
            rotation_degrees=int(body.get("rotation_degrees", 0)),
            brightness=float(body.get("brightness", 1.0)),
            contrast=float(body.get("contrast", 1.0)),
            bg_color=body.get("bg_color", "none"),
            scan_enhance=bool(body.get("scan_enhance", False)),
        )
    except (ValueError, TypeError, DocumentValidationError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"document": _serialize_document(request, updated)})


@require_POST
def id_card_layout_api(request):
    customer_token = get_or_create_customer_token(request)
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
        front_id = body.get("front_doc_id")
        back_id = body.get("back_doc_id")
        sheet_layout = body.get("sheet_layout", "sheet_a4")
        front_doc = get_object_or_404(
            UploadedDocument,
            id=front_id,
            customer_session_token=customer_token,
            status=UploadedDocument.Status.VALIDATED,
        )
        back_doc = None
        if back_id:
            back_doc = get_object_or_404(
                UploadedDocument,
                id=back_id,
                customer_session_token=customer_token,
                status=UploadedDocument.Status.VALIDATED,
            )
        updated = create_id_card_print_sheet(front_doc, back_doc=back_doc, sheet_layout=sheet_layout)
    except (ValueError, DocumentValidationError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"document": _serialize_document(request, updated)})


def access_document_view(request, token: str):
    """Serve private preview/edited/original documents only via valid short-lived signed token + caller authorization."""
    try:
        doc_id, variant = verify_document_access(token)
    except signing.SignatureExpired as exc:
        raise PermissionDenied("Document access link expired. Please refresh.") from exc
    except signing.BadSignature as exc:
        raise PermissionDenied("Invalid document access signature.") from exc

    doc = get_object_or_404(UploadedDocument, id=doc_id)
    if doc.status == UploadedDocument.Status.DELETED:
        raise Http404("Document deleted under retention policy.")

    authorized = False
    if request.user.is_authenticated:
        authorized = ShopStaff.objects.filter(
            shop=doc.shop,
            user=request.user,
            is_active=True,
        ).exists()
    if not authorized:
        session_tok = request.session.get("smartprint_customer_token")
        if session_tok and session_tok == doc.customer_session_token:
            authorized = True
    if not authorized:
        raise PermissionDenied("You are not authorized to access this private document.")

    if variant == "preview" and doc.preview_relative_path:
        rel_path = doc.preview_relative_path
    elif variant == "original":
        rel_path = doc.stored_relative_path
    else:
        rel_path = doc.effective_relative_path

    abs_path = private_path_to_abs(rel_path)
    if not abs_path.exists():
        raise Http404("Document file not found.")

    ctype, _ = mimetypes.guess_type(str(abs_path))
    resp = FileResponse(abs_path.open("rb"), content_type=ctype or "application/octet-stream")
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, max-age=120"
    resp["Content-Disposition"] = f'inline; filename="{doc.original_filename}"'
    return resp

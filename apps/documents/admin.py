from django.contrib import admin

from .models import DocumentPage, UploadedDocument


@admin.register(UploadedDocument)
class UploadedDocumentAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "shop", "file_type", "page_count", "status", "expires_at", "created_at")
    list_filter = ("file_type", "status", "shop")
    search_fields = ("original_filename", "sha256_hash")


@admin.register(DocumentPage)
class DocumentPageAdmin(admin.ModelAdmin):
    list_display = ("document", "page_number", "width_pt", "height_pt")

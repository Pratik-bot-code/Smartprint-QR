from django.urls import path

from . import views

app_name = "documents"

urlpatterns = [
    path("api/upload/<slug:shop_slug>/", views.upload_document_api, name="api_upload"),
    path("api/<uuid:doc_id>/rotate/", views.rotate_document_api, name="api_rotate"),
    path("api/<uuid:doc_id>/delete/", views.delete_document_api, name="api_delete"),
    path("api/<uuid:doc_id>/photo-studio/", views.photo_studio_api, name="api_photo_studio"),
    path("api/id-card-layout/", views.id_card_layout_api, name="api_id_card_layout"),
    path("access/<str:token>/", views.access_document_view, name="access"),
]

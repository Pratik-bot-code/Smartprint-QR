from django.urls import path

from . import views

app_name = "agent_api"

urlpatterns = [
    path("login/", views.desktop_login_api, name="login"),
    path("heartbeat/", views.agent_heartbeat_api, name="heartbeat"),
    path("rotate-token/", views.agent_rotate_token_api, name="rotate_token"),
    path("jobs/next/", views.agent_claim_jobs_api, name="claim_jobs"),
    path("jobs/<uuid:job_id>/document/", views.agent_download_job_document_api, name="job_document"),
    path("jobs/<uuid:job_id>/status/", views.agent_update_job_status_api, name="job_status"),
    path("desktop/orders/", views.desktop_orders_feed_api, name="desktop_orders"),
    path("desktop/orders/<uuid:order_id>/action/", views.desktop_order_action_api, name="desktop_order_action"),
    path("desktop/orders/<uuid:order_id>/preview/<uuid:item_id>/", views.desktop_order_item_file_api, {"mode": "preview"}, name="desktop_preview"),
    path("desktop/orders/<uuid:order_id>/file/<uuid:item_id>/", views.desktop_order_item_file_api, {"mode": "file"}, name="desktop_file"),
]

from django.urls import path

from apps.core import views as core_views
from apps.orders import dashboard_views as order_dash
from apps.pricing import views as pricing_views
from apps.printing import dashboard_views as print_dash
from apps.shops import views as shop_views

app_name = "dashboard"

urlpatterns = [
    path("", order_dash.dashboard_overview_view, name="overview"),
    path("orders/", order_dash.order_list_view, name="orders"),
    path("orders/<uuid:order_id>/", order_dash.order_detail_view, name="order_detail"),
    path("orders/<uuid:order_id>/action/", order_dash.order_action_view, name="order_action"),
    path("customers/", order_dash.customers_list_view, name="customers"),
    path("payments/", order_dash.payments_history_view, name="payments"),
    path("pricing/", pricing_views.pricing_dashboard_view, name="pricing"),
    path("qr/", shop_views.qr_management_view, name="qr_code"),
    path("qr/regenerate/", shop_views.regenerate_qr_view, name="qr_regenerate"),
    path("qr/preview/png/", shop_views.qr_preview_png_view, name="qr_preview_png"),
    path("qr/download/png/", shop_views.qr_download_png_view, name="qr_download_png"),
    path("qr/download/pdf/", shop_views.qr_download_pdf_view, name="qr_download_pdf"),
    path("printers/", print_dash.printers_dashboard_view, name="printers"),
    path("printers/job/<uuid:job_id>/action/", print_dash.print_job_action_view, name="print_job_action"),
    path("printers/agent/<uuid:agent_id>/action/", print_dash.agent_action_view, name="agent_action"),
    path("reports/", order_dash.sales_reports_view, name="reports"),
    path("staff/", shop_views.staff_management_view, name="staff"),
    path("settings/", shop_views.shop_settings_view, name="settings"),
    path("profile/", core_views.profile_account_view, name="profile"),
    path("audit-logs/", order_dash.audit_logs_view, name="audit_logs"),
]

from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("api/upi/initiate/<str:order_number>/", views.initiate_upi_api, name="api_upi_initiate"),
    path("api/upi/verify/<str:order_number>/", views.verify_upi_api, name="api_upi_verify"),
    path("api/upi/test-simulate/<str:order_number>/", views.simulate_upi_test_api, name="api_upi_test_simulate"),
    path("api/upi/manual-reference/<str:order_number>/", views.submit_manual_upi_api, name="api_manual_upi"),
    path("webhooks/razorpay/", views.razorpay_webhook_view, name="razorpay_webhook"),
]

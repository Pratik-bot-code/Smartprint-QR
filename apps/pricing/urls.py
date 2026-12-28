from django.urls import path

from . import views

app_name = "pricing"

urlpatterns = [
    path("quote/<slug:shop_slug>/", views.quote_order_api, name="api_quote"),
]

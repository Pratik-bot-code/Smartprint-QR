from django.urls import path

from . import views

app_name = "orders"

urlpatterns = [
    path("s/<slug:slug>/", views.customer_shop_portal, name="customer_shop_portal"),
    path("orders/api/submit/<slug:shop_slug>/", views.submit_order_api, name="api_submit_order"),
    path("track/", views.customer_order_lookup, name="order_lookup"),
    path("track/<str:order_number>/", views.customer_order_track, name="track_order"),
    path("orders/api/track/<str:order_number>/", views.customer_order_track_api, name="api_track_order"),
]

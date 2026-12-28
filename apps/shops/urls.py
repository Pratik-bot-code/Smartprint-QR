from django.urls import path

from . import views

app_name = "shops"

urlpatterns = [
    path("register-branch/", views.register_additional_shop_view, name="register_shop"),
    path("switch/<uuid:shop_id>/", views.switch_active_shop_view, name="switch_shop"),
]

from django.apps import AppConfig


class ShopsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.shops"
    verbose_name = "Printing Shops & Multi-Tenant SaaS"

    def ready(self) -> None:
        import apps.shops.signals  # noqa: F401

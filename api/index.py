"""Vercel WSGI entrypoint for SmartPrint QR."""
import logging
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

from django.core.wsgi import get_wsgi_application

app = get_wsgi_application()
application = app

# On Vercel cold start, ensure database schema exists and seed demo shop if empty
if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
    try:
        from django.core.management import call_command
        from django.db import connection
        from apps.shops.models import Shop

        if "shops_shop" not in connection.introspection.table_names():
            call_command("migrate", interactive=False, verbosity=0)
        if not Shop.objects.exists():
            call_command("seed_demo", verbosity=0)
    except Exception as exc:  # pragma: no cover - logged for Vercel diagnostics
        logging.getLogger("smartprint.vercel").warning("Cold-start bootstrap skipped: %s", exc)

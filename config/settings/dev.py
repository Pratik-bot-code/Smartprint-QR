"""Development settings for SmartPrint QR."""
import os

os.environ.setdefault("USE_SQLITE_FALLBACK", "True")

from .base import *  # noqa: E402, F403

DEBUG = True
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", True)  # noqa: F405
ALLOW_RAZORPAY_TEST_SIMULATOR = env_bool("ALLOW_RAZORPAY_TEST_SIMULATOR", True)  # noqa: F405

# Use standard static files storage in dev/tests so collectstatic isn't required for templates
STORAGES["staticfiles"] = {  # noqa: F405
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
}

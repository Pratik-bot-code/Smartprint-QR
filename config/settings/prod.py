"""Production settings for SmartPrint QR."""
from .base import *  # noqa: E402, F403

DEBUG = False
ALLOW_RAZORPAY_TEST_SIMULATOR = env_bool("ALLOW_RAZORPAY_TEST_SIMULATOR", IS_VERCEL and not RAZORPAY_KEY_ID)  # noqa: F405

if not IS_VERCEL and SECRET_KEY.startswith("dev-only-insecure"):  # noqa: F405
    raise RuntimeError("DJANGO_SECRET_KEY must be set to a strong secret in production.")

SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not IS_VERCEL)  # noqa: F405
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", True)  # noqa: F405
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", True)  # noqa: F405
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

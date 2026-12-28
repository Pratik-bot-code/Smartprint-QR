"""
Base Django 5.2 settings for SmartPrint QR.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import dj_database_url
from celery.schedules import crontab
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if IS_VERCEL:
        # Derive a deterministic deployment-consistent key across serverless containers if
        # DJANGO_SECRET_KEY was omitted; always set DJANGO_SECRET_KEY in Vercel for best security.
        seed_material = "|".join(
            [
                os.getenv("VERCEL_PROJECT_ID", ""),
                os.getenv("VERCEL_GIT_REPO_ID", ""),
                os.getenv("VERCEL_PROJECT_PRODUCTION_URL", ""),
                os.getenv("DATABASE_URL", "") or os.getenv("POSTGRES_URL", ""),
                "smartprint-qr-vercel-fallback-v1",
            ]
        )
        SECRET_KEY = hashlib.sha256(seed_material.encode("utf-8")).hexdigest()
    else:
        SECRET_KEY = "dev-only-insecure-change-me-smartprint-qr-secret-key-2026-xyz"
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "http://127.0.0.1:8000,http://localhost:8000",
)
if IS_VERCEL:
    if ".vercel.app" not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(".vercel.app")
    for env_host in (os.getenv("VERCEL_URL", "").strip(), os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()):
        if env_host:
            if env_host not in ALLOWED_HOSTS:
                ALLOWED_HOSTS.append(env_host)
            origin = f"https://{env_host}"
            if origin not in CSRF_TRUSTED_ORIGINS:
                CSRF_TRUSTED_ORIGINS.append(origin)
    if "https://*.vercel.app" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append("https://*.vercel.app")
SITE_BASE_URL = os.getenv(
    "SITE_BASE_URL",
    f"https://{os.getenv('VERCEL_PROJECT_PRODUCTION_URL') or os.getenv('VERCEL_URL')}"
    if (IS_VERCEL and (os.getenv("VERCEL_PROJECT_PRODUCTION_URL") or os.getenv("VERCEL_URL")))
    else "http://127.0.0.1:8000",
).rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "rest_framework",
    "corsheaders",
    # SmartPrint QR apps
    "apps.core.apps.CoreConfig",
    "apps.shops.apps.ShopsConfig",
    "apps.documents.apps.DocumentsConfig",
    "apps.pricing.apps.PricingConfig",
    "apps.orders.apps.OrdersConfig",
    "apps.payments.apps.PaymentsConfig",
    "apps.printing.apps.PrintingConfig",
    "apps.notifications.apps.NotificationsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.shops.middleware.ActiveShopMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.shops.context_processors.active_shop_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

_TEMP_ROOT = Path(tempfile.gettempdir())

# Database configuration: PostgreSQL in production, optional SQLite fallback in dev/tests/Vercel preview
DATABASE_URL = (
    os.getenv("DATABASE_URL")
    or os.getenv("POSTGRES_URL")
    or os.getenv("POSTGRES_PRISMA_URL")
    or os.getenv("POSTGRES_URL_NON_POOLING")
    or os.getenv("NEON_DATABASE_URL")
    or os.getenv("SUPABASE_DB_URL")
    or ""
).strip()
if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=0 if IS_VERCEL else 600,
            conn_health_checks=True,
        )
    }
elif env_bool("USE_SQLITE_FALLBACK", False):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
elif IS_VERCEL:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": _TEMP_ROOT / "smartprint_vercel.sqlite3",
        }
    }
else:
    raise RuntimeError(
        "DATABASE_URL is not configured and USE_SQLITE_FALLBACK is False. "
        "Set DATABASE_URL for PostgreSQL or enable USE_SQLITE_FALLBACK=True for development."
    )

AUTH_USER_MODEL = "core.User"

AUTHENTICATION_BACKENDS = [
    "apps.core.backends.SmartPrintAuthBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = IS_VERCEL
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

# Public media is strictly for non-sensitive shop logos and public shop QR posters
MEDIA_URL = "/media/"
MEDIA_ROOT = (_TEMP_ROOT / "smartprint_media") if IS_VERCEL else (BASE_DIR / "media")
if IS_VERCEL:
    MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

# Private media is NEVER served directly by Nginx/Django static URLs
_private_media_raw = os.getenv(
    "PRIVATE_MEDIA_ROOT",
    str(_TEMP_ROOT / "smartprint_private_media") if IS_VERCEL else "private_media",
)
PRIVATE_MEDIA_ROOT = (
    Path(_private_media_raw)
    if Path(_private_media_raw).is_absolute()
    else BASE_DIR / _private_media_raw
)
try:
    PRIVATE_MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
except OSError:
    PRIVATE_MEDIA_ROOT = _TEMP_ROOT / "smartprint_private_media"
    PRIVATE_MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_FILE_SIZE_MB = int(os.getenv("MAX_UPLOAD_FILE_SIZE_MB", "25"))
MAX_UPLOAD_FILE_SIZE_BYTES = MAX_UPLOAD_FILE_SIZE_MB * 1024 * 1024
MAX_ORDER_TOTAL_SIZE_MB = int(os.getenv("MAX_ORDER_TOTAL_SIZE_MB", "100"))
MAX_ORDER_TOTAL_SIZE_BYTES = MAX_ORDER_TOTAL_SIZE_MB * 1024 * 1024
DEFAULT_DOCUMENT_RETENTION_HOURS = int(os.getenv("DEFAULT_DOCUMENT_RETENTION_HOURS", "24"))
DOCUMENT_LINK_TTL_SECONDS = int(os.getenv("DOCUMENT_LINK_TTL_SECONDS", "600"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/"

# Session & Cookie Configuration
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "smartprint_sessionid"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14  # 14 days
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

CSRF_COOKIE_NAME = "smartprint_csrftoken"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "smartprint-qr-cache",
        "TIMEOUT": 300,
    }
}

# DRF settings
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "apps.printing.authentication.PrintAgentTokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "120/minute",
        "user": "300/minute",
        "upload": "30/minute",
        "agent": "600/minute",
    },
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
}

# Celery configuration
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "cleanup-expired-documents-hourly": {
        "task": "apps.documents.tasks.cleanup_expired_documents_task",
        "schedule": crontab(minute=15),
    },
    "expire-stale-print-leases": {
        "task": "apps.printing.tasks.expire_stale_leases_task",
        "schedule": crontab(minute="*/2"),
    },
}

# Payments (Razorpay UPI + Test Simulator)
PAYMENT_GATEWAY_PROVIDER = os.getenv("PAYMENT_GATEWAY_PROVIDER", "razorpay")
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
ALLOW_RAZORPAY_TEST_SIMULATOR = env_bool("ALLOW_RAZORPAY_TEST_SIMULATOR", DEBUG)

# Email Notifications
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "SmartPrint QR <no-reply@smartprintqr.local>")

# Optional WhatsApp Business Cloud API
WHATSAPP_API_ENABLED = env_bool("WHATSAPP_API_ENABLED", False)
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")

# Logging (use temp dir or console-only on read-only serverless environments like Vercel)
LOG_DIR = (_TEMP_ROOT / "smartprint_logs") if IS_VERCEL else (BASE_DIR / "logs")
_log_handlers = ["console"]
_handlers_cfg = {
    "console": {
        "class": "logging.StreamHandler",
        "formatter": "verbose",
    },
}
try:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _handlers_cfg["file"] = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(LOG_DIR / "smartprint.log"),
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 5,
        "formatter": "verbose",
    }
    _log_handlers.append("file")
except OSError:
    pass

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name} {message}",
            "style": "{",
        },
    },
    "handlers": _handlers_cfg,
    "root": {
        "handlers": _log_handlers,
        "level": "INFO",
    },
}

import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

IS_TEST_CMD = "test" in sys.argv
IS_MIGRATION_CMD = any(cmd in sys.argv for cmd in ("migrate", "makemigrations", "dbshell"))

DEBUG = os.getenv("DEBUG", "False").lower() in ("1", "true", "yes")
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if not SECRET_KEY:
    if DEBUG or IS_TEST_CMD:
        SECRET_KEY = "django-insecure-local-dev-only-key"
    else:
        raise ImproperlyConfigured(
            "SECRET_KEY environment variable must be set when DEBUG is False."
        )

IS_VERCEL = bool(os.getenv("VERCEL"))

ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if h.strip()
]
if IS_VERCEL and ".vercel.app" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(".vercel.app")

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "CSRF_TRUSTED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if o.strip()
]
for _vercel_host_var in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
    _vhost = os.getenv(_vercel_host_var, "").strip()
    if _vhost:
        _origin = f"https://{_vhost}"
        if _origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_origin)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    # Local apps
    "apps.accounts",
    "apps.hostels",
    "apps.tenants",
    "apps.payments",
    "apps.notifications",
    "apps.pwa",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.middleware.FastPageCacheMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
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
                "apps.accounts.context_processors.topbar_notifications",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Database configuration: Supabase PostgreSQL via DATABASE_URL, SQLite fallback for local dev/tests
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DIRECT_DATABASE_URL = os.getenv("DIRECT_DATABASE_URL", "").strip()

ACTIVE_DB_URL = "" if IS_TEST_CMD else (
    DIRECT_DATABASE_URL if (IS_MIGRATION_CMD and DIRECT_DATABASE_URL) else DATABASE_URL
)

if ACTIVE_DB_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            ACTIVE_DB_URL,
            conn_max_age=60,  # Reuse pooled connections on warm instances to eliminate per-request TLS handshakes
            conn_health_checks=True,
            ssl_require=True,
        )
    }
    # Mandatory when connecting through Supavisor / PgBouncer in transaction mode (port 6543)
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
    DATABASES["default"].setdefault("OPTIONS", {})
    # Disable psycopg v3 prepared statements (breaks/hangs on Supavisor port 6543)
    DATABASES["default"]["OPTIONS"]["prepare_threshold"] = None
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.getenv("TIME_ZONE", "Africa/Accra")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# Supabase Storage for Tenant Profile Pictures (falls back to local media/ if not set)
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "tenant-photos").strip()

USE_SUPABASE_STORAGE = bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY and not IS_TEST_CMD)

STORAGES = {
    "default": {
        "BACKEND": (
            "apps.tenants.storage.SupabaseStorage"
            if USE_SUPABASE_STORAGE
            else "django.core.files.storage.FileSystemStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if IS_TEST_CMD
            else (
                "whitenoise.storage.CompressedStaticFilesStorage"
                if IS_VERCEL
                else "whitenoise.storage.CompressedManifestStaticFilesStorage"
            )
        ),
    },
}
if IS_VERCEL:
    WHITENOISE_USE_FINDERS = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/staff/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/staff/"
ADMIN_URL = os.getenv("ADMIN_URL", "admin/").strip().lstrip("/")
if not ADMIN_URL.endswith("/"):
    ADMIN_URL += "/"

# Email (Brevo REST API v3 for xkeysib-* keys, Brevo SMTP relay for xsmtpsib-* keys, console fallback in local dev)
from email.utils import parseaddr

BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "HostelFlow <noreply@example.com>")
if BREVO_API_KEY.startswith("xsmtpsib-"):
    EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp-relay.brevo.com")
    EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() in ("true", "1", "yes")
    EMAIL_HOST_USER = (
        os.getenv("BREVO_SMTP_LOGIN", "").strip()
        or os.getenv("EMAIL_HOST_USER", "").strip()
        or parseaddr(DEFAULT_FROM_EMAIL)[1]
    )
    EMAIL_HOST_PASSWORD = BREVO_API_KEY
    EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "15"))
elif BREVO_API_KEY:
    EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "anymail.backends.brevo.EmailBackend")
    ANYMAIL = {"BREVO_API_KEY": BREVO_API_KEY}
else:
    EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")

# Paystack Online Payments (MoMo / Card)
PAYSTACK_PUBLIC_KEY = os.getenv("PAYSTACK_PUBLIC_KEY", "").strip()
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "").strip()

# SMS Gateway (Arkesel / Hubtel / mNotify Ghana)
SMS_PROVIDER = os.getenv("SMS_PROVIDER", "").strip().lower()
SMS_SENDER_ID = os.getenv("SMS_SENDER_ID", "HostelFlow").strip()
ARKESEL_API_KEY = os.getenv("ARKESEL_API_KEY", "").strip()
HUBTEL_CLIENT_ID = os.getenv("HUBTEL_CLIENT_ID", "").strip()
HUBTEL_CLIENT_SECRET = os.getenv("HUBTEL_CLIENT_SECRET", "").strip()
MNOTIFY_API_KEY = os.getenv("MNOTIFY_API_KEY", "").strip()

# WhatsApp Cloud API (Meta)
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v21.0").strip()

# Web Push (VAPID)
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip().strip('"').strip("'")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip().strip('"').strip("'")
VAPID_CLAIMS_EMAIL = os.getenv("VAPID_CLAIMS_EMAIL", "mailto:admin@hostelflow.app").strip().strip('"').strip("'")

# Fast in-process caching for hot counts and live revision checks
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "hostelflow-fast-cache",
        "TIMEOUT": 15,
    }
}

# Session timeout (8 hours idle expiry, sliding window)
SESSION_COOKIE_AGE = int(os.getenv("SESSION_COOKIE_AGE", "28800"))
SESSION_SAVE_EVERY_REQUEST = True

# Structured logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "structured": {
            "format": "%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "structured",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.getenv("LOG_LEVEL", "INFO"),
    },
}

# Optional Sentry error monitoring (activates when SENTRY_DSN is set and sentry-sdk is installed)
SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()
if SENTRY_DSN and not IS_TEST_CMD:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[DjangoIntegration()],
            traces_sample_rate=0.1,
            send_default_pii=False,
        )
    except ImportError:
        pass

# Production security defaults
if not DEBUG and not IS_TEST_CMD:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

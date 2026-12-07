"""
Django settings for the Smart Port Operations Decision Support System (PODSS).

Scope: operational coordination only. No banking, payment, financing, duty/fee
processing or other monetary workflow is implemented (see TBPM report v1.1).
"""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


# Render sets RENDER=true; Vercel sets VERCEL=1. Either means production.
ON_RENDER = env_bool("RENDER")
ON_VERCEL = env_bool("VERCEL")
ON_PRODUCTION = ON_RENDER or ON_VERCEL

DEBUG = env_bool("DJANGO_DEBUG", not ON_PRODUCTION)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or (
    "django-insecure-dev-only-change-me-before-any-pilot-deployment" if DEBUG else None
)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when DEBUG is off.")

ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o]
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")
# Vercel sets VERCEL_URL to the per-deployment hostname and
# VERCEL_PROJECT_PRODUCTION_URL to the stable production hostname.
for _vercel_host in filter(None, [
    os.environ.get("VERCEL_URL"),
    os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"),
]):
    ALLOWED_HOSTS.append(_vercel_host)
    CSRF_TRUSTED_ORIGINS.append(f"https://{_vercel_host}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "operations",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "operations.demo.PublicDemoMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "podss.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "operations.context_processors.podss",
            ],
        },
    },
]

WSGI_APPLICATION = "podss.wsgi.application"

# PostgreSQL via DATABASE_URL (Render provides it), as recommended in the
# report's data quality/storage layer. Falls back to SQLite for local work.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = os.environ.get("PODSS_TIME_ZONE", "Africa/Lagos")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "operations:dashboard"
LOGOUT_REDIRECT_URL = "login"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
if not DEBUG:
    # Render terminates TLS at its proxy and forwards the original scheme.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", 3600))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
}

# --- PODSS decision-support settings -------------------------------------
PODSS = {
    # Length of each forecast window and how far ahead to forecast.
    "WINDOW_HOURS": int(os.environ.get("PODSS_WINDOW_HOURS", 4)),
    "HORIZON_HOURS": int(os.environ.get("PODSS_HORIZON_HOURS", 24)),
    # Target utilisation the recommender tries to bring overloaded windows down to.
    "TARGET_UTILISATION": float(os.environ.get("PODSS_TARGET_UTILISATION", 0.85)),
    # Show-up rate used when there is too little history to estimate it.
    "DEFAULT_SHOW_RATE": 0.9,
    # Minimum completed/no-show appointments before the historical show rate is trusted.
    "MIN_HISTORY_FOR_RATE": 50,
    # Shadow mode: accepted recommendations are logged but NOT applied to
    # appointments (roadmap phase 5, controlled pilot).
    "SHADOW_MODE": env_bool("PODSS_SHADOW_MODE", False),
    # Start of the pilot period; KPIs are split into baseline (before) and pilot (after).
    "PILOT_START": os.environ.get("PODSS_PILOT_START", ""),
    # Public read-only demo for visitors who are not signed in. Only active while
    # every data source is synthetic (see operations/demo.py).
    "PUBLIC_DEMO": env_bool("PODSS_PUBLIC_DEMO", True),
    # Records older than this multiple of their source's refresh interval are flagged stale.
    "STALE_FACTOR": float(os.environ.get("PODSS_STALE_FACTOR", 1.5)),
}

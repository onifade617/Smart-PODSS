"""
Django settings for the Smart Port Operations Decision Support System (PODSS).

Scope: operational coordination only. No banking, payment, financing, duty/fee
processing or other monetary workflow is implemented (see TBPM report v1.1).
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-dev-only-change-me-before-any-pilot-deployment",
)
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]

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
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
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

# SQLite for the prototype; set POSTGRES_DB (and friends) to use PostgreSQL,
# as recommended in the report's data quality/storage layer.
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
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

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "operations:dashboard"
LOGOUT_REDIRECT_URL = "login"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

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
    # Records older than this multiple of their source's refresh interval are flagged stale.
    "STALE_FACTOR": float(os.environ.get("PODSS_STALE_FACTOR", 1.5)),
}

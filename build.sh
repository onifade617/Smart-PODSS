#!/usr/bin/env bash
# Render build step: install, collect static files, migrate, and optionally
# create an admin account and load demo data.
set -o errexit

# On Render or Vercel, refuse to fall back to SQLite.
if { [ -n "$RENDER" ] || [ -n "$VERCEL" ]; } && [ -z "$DATABASE_URL" ]; then
  echo "ERROR: DATABASE_URL is not set. Add your PostgreSQL connection string in the hosting provider's environment settings." >&2
  exit 1
fi

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Create the first superuser from DJANGO_SUPERUSER_USERNAME / _EMAIL / _PASSWORD
# (only if it does not exist yet).
if [ -n "$DJANGO_SUPERUSER_USERNAME" ] && [ -n "$DJANGO_SUPERUSER_PASSWORD" ]; then
  python manage.py createsuperuser --no-input || echo "Superuser already exists - skipping."
fi

# PODSS_SEED_DEMO=1 loads labelled synthetic demo data. It WIPES operational
# data first, so turn it off again once real data is in use.
if [ "$PODSS_SEED_DEMO" = "1" ]; then
  python manage.py seed_demo --password "${PODSS_DEMO_PASSWORD:?Set PODSS_DEMO_PASSWORD to seed demo users}"
fi

# Read-only reviewer login (Viewer role) for programme assessors.
if [ -n "$PODSS_REVIEWER_PASSWORD" ]; then
  python manage.py ensure_reviewer
fi

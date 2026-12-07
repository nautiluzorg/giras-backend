#!/usr/bin/env sh
set -eu

if [ "${RUN_COLLECTSTATIC:-true}" = "true" ]; then
  echo "[giras-backend] Collecting static files..."
  python manage.py collectstatic --noinput
fi

if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  echo "[giras-backend] Running database migrations..."
  python manage.py migrate --noinput
fi

echo "[giras-backend] Starting Gunicorn..."
exec gunicorn -c /app/gunicorn.conf.py config.wsgi:application

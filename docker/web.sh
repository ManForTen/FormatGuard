#!/bin/sh
set -eu
python web/manage.py migrate --noinput
python web/manage.py bootstrap_web
unset WEB_ADMIN_PASSWORD WEB_USER_PASSWORD
python web/manage.py collectstatic --noinput
exec gunicorn web.config.wsgi:application --bind 0.0.0.0:8000 --threads 4 --timeout 65 --graceful-timeout 35

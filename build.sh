#!/usr/bin/env bash
# Render build step: install, collect static files, migrate, create the cache table, create the admin.
set -o errexit

pip install --upgrade pip
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
python manage.py createcachetable
python manage.py create_admin_from_env

#!/bin/sh
# Runs before the services start: applies the committed migrations,
# then hands off to the service command.
set -e

echo "==> Waiting for database..."
until python -c "
import os, sys, dj_database_url, psycopg2
cfg = dj_database_url.config(default=os.getenv('DATABASE_URL', ''))
try:
    psycopg2.connect(
        dbname=cfg['NAME'], user=cfg['USER'], password=cfg['PASSWORD'],
        host=cfg['HOST'], port=cfg['PORT'] or 5432,
    ).close()
except Exception as exc:
    print(exc, file=sys.stderr)
    sys.exit(1)
" 2>/dev/null; do
    sleep 1
done

echo "==> migrate"
python manage.py migrate --noinput

exec "$@"

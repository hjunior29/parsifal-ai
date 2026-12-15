#!/bin/sh
# Container entrypoint, also used by the native (systemd) install: deploy/systemd/parsifal.service.
#   serve            back up (when migrations wait), migrate, load default sources and start gunicorn (default);
#                    with PARSIFAL_COLLECTSTATIC=True (native installs) it also collects the static files first
#   init [...]       bootstrap the instance (see `manage.py init --help`), e.g. init --username admin --token cli
#   manage [...]     run any manage.py command
#   <anything else>  executed as-is
set -e

# The repository root: /app in the image, wherever it was cloned in a native install.
cd "$(dirname "$0")/.."

case "$1" in
  serve)
    # No database yet (a new instance, or the landing's ephemeral disk): start from the image's migrated empty one.
    DB_FILE="${PARSIFAL_DATA_DIR:-./data}/parsifal.sqlite3"
    if [ -z "${DATABASE_URL:-}" ] && [ -f seed.sqlite3 ] && [ ! -e "$DB_FILE" ]; then
      mkdir -p "$(dirname "$DB_FILE")" && cp seed.sqlite3 "$DB_FILE"
    fi
    # Migrations only when some are waiting (an ordinary boot skips them: a stopped Fly.io machine wakes up faster),
    # with a backup first when the database has data already.
    if ! python manage.py migrate --check >/dev/null 2>&1; then
      if python manage.py showmigrations --plan | grep -q '\[X\]'; then
        python manage.py backup --keep "${PARSIFAL_BACKUP_KEEP:-10}"
      fi
      python manage.py migrate --noinput
    fi
    if [ "${PARSIFAL_COLLECTSTATIC:-False}" = "True" ]; then
      python manage.py collectstatic --noinput -v0
    fi
    python manage.py load_default_sources
    exec gunicorn parsifal.wsgi:application \
      --bind "${BIND:-0.0.0.0}:${PORT:-8000}" \
      --workers "${GUNICORN_WORKERS:-2}" \
      --timeout "${GUNICORN_TIMEOUT:-120}" \
      --access-logfile - \
      --error-logfile -
    ;;
  init)
    shift
    exec python manage.py init "$@"
    ;;
  manage)
    shift
    exec python manage.py "$@"
    ;;
  *)
    exec "$@"
    ;;
esac

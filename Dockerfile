FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/hjunior29/parsifal-ai" \
      org.opencontainers.image.description="Parsifal: systematic literature reviews" \
      org.opencontainers.image.licenses="MIT"

# The release tag without the "v" (set by .github/workflows/release.yml); empty outside a release.
ARG PARSIFAL_VERSION=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=parsifal.settings.production \
    PARSIFAL_DATA_DIR=/data \
    PARSIFAL_STATIC_ROOT=/app/staticfiles \
    DEBUG=False \
    ALLOWED_HOSTS=* \
    PORT=8000 \
    PARSIFAL_VERSION=${PARSIFAL_VERSION}

WORKDIR /app

COPY requirements/ requirements/
RUN pip install --no-cache-dir -r requirements/production.txt

COPY . .

# Static files are collected into the image (served by WhiteNoise); the data directory is a volume.
RUN SECRET_KEY=build-only python manage.py collectstatic --noinput && mkdir -p /data

# An empty database already migrated (with the default sources): a data directory without a database starts from a
# copy of it instead of running every migration, so a fresh boot (the landing, a new instance) takes a second.
RUN SECRET_KEY=build-only PARSIFAL_DATA_DIR=/tmp/seed sh -c '\
      python manage.py migrate --noinput -v0 && python manage.py load_default_sources -v0 && \
      python -c "import sqlite3; c = sqlite3.connect(\"/tmp/seed/parsifal.sqlite3\"); c.execute(\"PRAGMA wal_checkpoint(TRUNCATE)\"); c.execute(\"PRAGMA journal_mode=DELETE\"); c.close()" && \
      mv /tmp/seed/parsifal.sqlite3 /app/seed.sqlite3' && rm -rf /tmp/seed

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=5 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'))"

ENTRYPOINT ["/app/bin/entrypoint.sh"]
CMD ["serve"]

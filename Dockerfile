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

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=5 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'))"

ENTRYPOINT ["/app/bin/entrypoint.sh"]
CMD ["serve"]

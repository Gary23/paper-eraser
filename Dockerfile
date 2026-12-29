FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 AUTH_DB_PATH=/app/data/paper_eraser_auth.db \
    MISTAKE_DB_PATH=/app/data/paper_eraser_mistakes.db \
    MISTAKE_MEDIA_DIR=/app/data/mistakes_media \
    UVICORN_FORWARDED_ALLOW_IPS=127.0.0.1,172.16.0.0/12

ARG APT_MIRROR=
RUN if [ -n "$APT_MIRROR" ]; then sed -i "s|deb.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends fonts-wqy-microhei \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

ARG PIP_INDEX_URL=

WORKDIR /app
COPY pyproject.toml README.md ./
COPY backend/src/ backend/src/
RUN if [ -n "$PIP_INDEX_URL" ]; then export PIP_INDEX_URL; else unset PIP_INDEX_URL; fi \
    && pip install --no-cache-dir --only-binary opencv-python-headless ".[api,http,cv]" \
    && python -c "import cv2, pillow_heif, paper_eraser.api" \
    && useradd --system --user-group --no-create-home appuser \
    && mkdir -p /app/data/mistakes_media \
    && chown appuser:appuser /app/data /app/data/mistakes_media

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).close()"]

CMD ["uvicorn", "paper_eraser.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]

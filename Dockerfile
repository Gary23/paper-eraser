FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 AUTH_DB_PATH=/app/data/paper_eraser_auth.db \
    UVICORN_FORWARDED_ALLOW_IPS=127.0.0.1,172.16.0.0/12

ARG PIP_INDEX_URL=

WORKDIR /app
COPY pyproject.toml README.md ./
COPY backend/src/ backend/src/
RUN if [ -n "$PIP_INDEX_URL" ]; then export PIP_INDEX_URL; else unset PIP_INDEX_URL; fi \
    && pip install --no-cache-dir --only-binary opencv-python-headless ".[api,http,cv]" \
    && python -c "import cv2, pillow_heif, paper_eraser.api" \
    && useradd --system --user-group --no-create-home appuser \
    && mkdir -p /app/data \
    && chown appuser:appuser /app/data

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).close()"]

CMD ["uvicorn", "paper_eraser.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]

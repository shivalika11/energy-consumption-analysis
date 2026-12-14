FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TESSERACT_CMD=/usr/bin/tesseract

RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        tesseract-ocr \
        tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/backend/requirements.txt

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /home/app app

COPY --chown=app:app backend/ /app/backend/
COPY --chown=app:app frontend/ /app/frontend/

RUN mkdir -p /app/backend/instance /app/backend/uploads \
    && chown -R app:app /app/backend/instance /app/backend/uploads

WORKDIR /app/backend
USER app

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=3).read()"

CMD ["gunicorn", "--no-control-socket", "--bind=0.0.0.0:5000", "--workers=2", "--threads=4", "--timeout=120", "app:app"]

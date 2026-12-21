FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

FROM python:3.11-slim

WORKDIR /app

RUN useradd --create-home --shell /bin/bash appuser \
    && install -d -o appuser -g appuser /app/reports

COPY --from=builder /root/.local /home/appuser/.local
COPY --chown=appuser:appuser web.py gunicorn.conf.py ./
COPY --chown=appuser:appuser ai/ ./ai/
COPY --chown=appuser:appuser analysis/ ./analysis/
COPY --chown=appuser:appuser config/ ./config/
COPY --chown=appuser:appuser models/ ./models/
COPY --chown=appuser:appuser utils/ ./utils/
COPY --chown=appuser:appuser static/ ./static/
COPY --chown=appuser:appuser templates/ ./templates/

ENV PATH=/home/appuser/.local/bin:$PATH
ENV PYTHONUNBUFFERED=1

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3006/health', timeout=3).read()" || exit 1

EXPOSE 3006

USER appuser

CMD ["gunicorn", "--bind", "0.0.0.0:3006", "--workers", "2", "--threads", "4", "web:app"]

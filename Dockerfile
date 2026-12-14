FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCOUT_DB=/data/scout.db SCOUT_CACHE_DIR=/data/cache
WORKDIR /app

COPY pyproject.toml README.md ./
COPY scout ./scout
RUN pip install --no-cache-dir . && useradd --create-home scout && mkdir /data && chown scout /data

USER scout
EXPOSE 8000
CMD ["sh", "-c", "uvicorn scout.server:app --host 0.0.0.0 --port ${PORT:-8000}"]

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    KASBOEK_DB_PATH=/data/kasboek.db

# The app runs as this non-root user; the entrypoint drops root privileges.
RUN useradd --create-home --uid 1000 kasboek \
    && mkdir /data \
    && chown kasboek:kasboek /data

WORKDIR /app

# Dependencies first, so code changes do not invalidate this layer. requirements.lock
# (scripts/lock_requirements.sh) holds the exact version and SHA-256 hash of every package,
# also those requirements.txt pulls in, so the image runs what the lockfile says and
# --require-hashes refuses any other file.
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

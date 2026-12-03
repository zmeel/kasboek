#!/bin/sh
# Start Kasboek: make /data writable, drop root, migrate the database, run the web server.
set -eu

if [ "$(id -u)" = "0" ]; then
    # A bind-mounted ./data folder is often owned by root; hand it to the app user.
    chown -R kasboek:kasboek /data
    exec setpriv --reuid=kasboek --regid=kasboek --init-groups "$0" "$@"
fi

alembic upgrade head
exec uvicorn --factory app.main:create_app \
    --host 0.0.0.0 --port 8000 \
    --log-level "${KASBOEK_LOG_LEVEL:-info}"

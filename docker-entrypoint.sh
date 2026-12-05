#!/bin/sh
set -e

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

exec "$APP_DIR/venv/bin/python" -m uvicorn app.main:app \
    --host "${HOST:-0.0.0.0}" --port "${PORT:-1950}"

#!/bin/bash

# Formula 1 Live Timing API Service Script

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PID_FILE="$APP_DIR/.server.pid"
VENV_DIR="$APP_DIR/venv"
PYTHON="${PYTHON:-python3.13}"

if [ -f "$APP_DIR/instance.env" ]; then
    set -a; . "$APP_DIR/instance.env"; set +a
fi

HOST="${HOST:-127.0.0.1}"
export PORT="${PORT:-1950}"

rotate_server_log() {
    [ -f "$1" ] || return 0
    size=$(wc -c < "$1" | tr -d ' ')
    [ "$size" -gt 10485760 ] || return 0
    i=5
    rm -f "$1.$i"
    while [ "$i" -gt 1 ]; do
        prev=$((i - 1))
        [ -f "$1.$prev" ] && mv "$1.$prev" "$1.$i"
        i=$prev
    done
    mv "$1" "$1.1"
}

ensure_venv() {
    if [ -x "$VENV_DIR/bin/python" ]; then
        return 0
    fi
    echo "No virtualenv at $VENV_DIR — creating it (first run)..."
    if ! command -v "$PYTHON" > /dev/null 2>&1; then
        echo "Error: '$PYTHON' not found on PATH. Install Python 3.13, or set PYTHON=/path/to/python."
        return 1
    fi
    if ! "$PYTHON" -m venv "$VENV_DIR"; then
        echo "Error: failed to create the virtualenv."
        return 1
    fi
    echo "Installing dependencies (this runs once)..."
    "$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
    if ! "$VENV_DIR/bin/python" -m pip install -r "$APP_DIR/requirements.txt"; then
        echo "Error: dependency install failed. Fix the error above and re-run."
        return 1
    fi
    echo "Virtualenv ready."
}

start() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            echo "Server is already running (PID: $PID)"
            return 1
        else
            rm -f "$PID_FILE"
        fi
    fi

    echo "Starting server..."
    cd "$APP_DIR"
    ensure_venv || return 1
    source "$VENV_DIR/bin/activate"

    LOG_DIR="$("$VENV_DIR/bin/python" -c "from app import settings; print(settings.LOG_HOME)")"
    mkdir -p "$LOG_DIR"
    LOG_FILE="$LOG_DIR/server.log"
    rotate_server_log "$LOG_FILE"

    PYTHONFAULTHANDLER=1 nohup "$VENV_DIR/bin/python" -m uvicorn app.main:app --host "$HOST" --port "$PORT" >> "$LOG_FILE" 2>&1 &
    PID=$!
    echo $PID > "$PID_FILE"
    sleep 1

    if ps -p "$PID" > /dev/null 2>&1; then
        echo "Server started (PID: $PID)"
        echo "Listening on http://$HOST:$PORT"
        echo "Log file: $LOG_FILE"
    else
        echo "Failed to start server. Check $LOG_FILE for details."
        rm -f "$PID_FILE"
        return 1
    fi
}

stop() {
    if [ ! -f "$PID_FILE" ]; then
        echo "Server is not running (no PID file)"
        return 1
    fi

    PID=$(cat "$PID_FILE")
    if ! ps -p "$PID" > /dev/null 2>&1; then
        echo "Server is not running (stale PID file)"
        rm -f "$PID_FILE"
        return 1
    fi

    echo "Stopping server (PID: $PID)..."
    kill "$PID"

    for i in {1..10}; do
        if ! ps -p "$PID" > /dev/null 2>&1; then
            echo "Server stopped"
            rm -f "$PID_FILE"
            return 0
        fi
        sleep 1
    done

    echo "Force killing server..."
    kill -9 "$PID" 2>/dev/null
    rm -f "$PID_FILE"
    echo "Server stopped"
}

restart() {
    stop
    sleep 1
    start
}

status() {
    if [ ! -f "$PID_FILE" ]; then
        echo "Server is not running"
        return 1
    fi

    PID=$(cat "$PID_FILE")
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "Server is running (PID: $PID)"
        echo "Listening on http://$HOST:$PORT"

        if command -v curl > /dev/null 2>&1; then
            if curl -s "http://localhost:$PORT/health" > /dev/null 2>&1; then
                echo "Health check: OK"
            else
                echo "Health check: Not responding"
            fi
        fi
        return 0
    else
        echo "Server is not running (stale PID file)"
        rm -f "$PID_FILE"
        return 1
    fi
}

case "$1" in
    start)
        start
        ;;
    stop)
        stop
        ;;
    restart)
        restart
        ;;
    status)
        status
        ;;
    install)
        ensure_venv
        ;;
    *)
        echo "Usage: $0 {start|stop|restart|status|install}"
        exit 1
        ;;
esac

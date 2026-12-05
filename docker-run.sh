#!/usr/bin/env bash
# Docker launcher for F1Unleashed end users (Mac/Linux). Builds the image from
# this checkout and runs it as a background container, with the data
# directory and port configurable via instance.env (see instance.env.example)
# or environment variables of the same name.
#
# Usage: ./docker-run.sh install|start|stop|restart|status|logs
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [ -f instance.env ]; then
    set -a
    source instance.env
    set +a
fi

PORT="${PORT:-1950}"
F1UNLEASHED_DOCKER_DATA_DIR="${F1UNLEASHED_DOCKER_DATA_DIR:-$PWD/f1unleashed-data}"
F1UNLEASHED_TMPFS_SIZE="${F1UNLEASHED_TMPFS_SIZE:-2g}"
IMAGE="f1unleashed:local"
CONTAINER="f1unleashed"

cmd="${1:-}"

case "$cmd" in
    install)
        docker build -t "$IMAGE" .
        ;;
    start)
        mkdir -p "$F1UNLEASHED_DOCKER_DATA_DIR"
        if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
            docker build -t "$IMAGE" .
        fi
        docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
        PROJECTION_ARGS=()
        if [ -n "${APP_PROJECTION:-}" ]; then
            PROJECTION_ARGS+=(-e "APP_PROJECTION=$APP_PROJECTION")
        fi
        if [ -n "${APP_PROJECTION_STATS:-}" ]; then
            PROJECTION_ARGS+=(-e "APP_PROJECTION_STATS=$APP_PROJECTION_STATS")
        fi
        for v in APP_SESSION_PROFILE APP_SESSION_PROFILE_INTERVAL_MS APP_PROCESSOR_STATS; do
            if [ -n "${!v:-}" ]; then
                PROJECTION_ARGS+=(-e "$v=${!v}")
            fi
        done
        DEBUG_ARGS=()
        if [ "${F1U_LOGIN_GDB:-}" = "1" ]; then
            DEBUG_ARGS=(-e F1U_LOGIN_GDB=1 --cap-add=SYS_PTRACE --security-opt seccomp=unconfined)
        fi
        docker run -d --name "$CONTAINER" --restart unless-stopped \
            -p "127.0.0.1:$PORT:1950" \
            -v "$F1UNLEASHED_DOCKER_DATA_DIR:/f1unleashed-data" \
            --tmpfs "/tmp:rw,mode=1777,size=$F1UNLEASHED_TMPFS_SIZE" \
            ${DEBUG_ARGS[@]+"${DEBUG_ARGS[@]}"} \
            ${PROJECTION_ARGS[@]+"${PROJECTION_ARGS[@]}"} \
            "$IMAGE"
        echo "F1Unleashed running at http://localhost:$PORT"
        echo "Data directory: $F1UNLEASHED_DOCKER_DATA_DIR"
        ;;
    stop)
        docker stop "$CONTAINER"
        ;;
    restart)
        docker restart "$CONTAINER"
        ;;
    status)
        docker ps --filter "name=$CONTAINER"
        ;;
    logs)
        docker logs -f "$CONTAINER"
        ;;
    *)
        echo "Usage: $0 install|start|stop|restart|status|logs"
        exit 1
        ;;
esac

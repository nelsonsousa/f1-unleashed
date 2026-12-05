#!/bin/bash
set -u
BATCH_DIR="${BATCH_DIR:-/opt/batch}"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

if [ "$#" -eq 0 ]; then
    echo "usage: --commit REF [--baseline REF] [--out DIR] [--cpus N] [--no-baseline-run]" >&2
    echo "       [--update-expectations] [--allow-req-drift] [--skip-scenarios]" >&2
    echo "mounts: -v <git common dir>:/repo.git:ro -v <host out dir>:/out" >&2
    exit 2
fi

python "$BATCH_DIR/run_batch.py" "$@"
rc=$?
echo "output folder inside the container: /out"
exit "$rc"

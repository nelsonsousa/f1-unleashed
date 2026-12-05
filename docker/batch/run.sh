#!/bin/bash
set -u

DOCKER="${DOCKER:-docker}"
IMAGE="f1unleashed-batch"
OUT="$PWD/batch-out"
CPUS="4"
MEMORY="6g"
BUILD=0
PASS=()
REF_IDX=()
REF_NAME=()
REF_EQ=()

usage() {
    echo "usage: docker/batch/run.sh --commit REF [--baseline REF] [--out DIR] [--cpus N] [--memory M]" >&2
    echo "       [--image NAME] [--build] [--no-baseline-run] [--update-expectations]" >&2
    echo "       [--allow-req-drift] [--skip-scenarios]" >&2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --out) OUT="$2"; shift 2 ;;
        --cpus) CPUS="$2"; shift 2 ;;
        --memory) MEMORY="$2"; shift 2 ;;
        --image) IMAGE="$2"; shift 2 ;;
        --build) BUILD=1; shift ;;
        --commit|--baseline)
            if [ "$#" -lt 2 ]; then
                echo "ERROR: $1 needs a value" >&2
                exit 2
            fi
            PASS+=("$1" "$2")
            REF_IDX+=("$(( ${#PASS[@]} - 1 ))")
            REF_NAME+=("$1")
            REF_EQ+=(0)
            shift 2 ;;
        --commit=*|--baseline=*)
            PASS+=("$1")
            REF_IDX+=("$(( ${#PASS[@]} - 1 ))")
            REF_NAME+=("${1%%=*}")
            REF_EQ+=(1)
            shift ;;
        -h|--help) usage; exit 2 ;;
        *) PASS+=("$1"); shift ;;
    esac
done

if [ "${#PASS[@]}" -eq 0 ]; then
    usage
    exit 2
fi

GIT_COMMON="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || {
    echo "ERROR: run this from inside a checkout of the repository" >&2
    exit 2
}

for n in "${!REF_IDX[@]}"; do
    i="${REF_IDX[$n]}"
    name="${REF_NAME[$n]}"
    ref="${PASS[$i]}"
    if [ "${REF_EQ[$n]}" -eq 1 ]; then
        ref="${ref#*=}"
    fi
    case "$ref" in
        -*|"") echo "ERROR: invalid ref '$ref' for $name" >&2; exit 2 ;;
    esac
    sha="$(git rev-parse --verify --quiet "$ref^{commit}" 2>/dev/null)" || {
        echo "ERROR: cannot resolve $name '$ref' to a commit in this checkout" >&2
        exit 2
    }
    if [ "${REF_EQ[$n]}" -eq 1 ]; then
        PASS[$i]="$name=$sha"
    else
        PASS[$i]="$sha"
    fi
done

case "$OUT" in
    /*) ;;
    *) OUT="$PWD/$OUT" ;;
esac
mkdir -p "$OUT" || exit 2

if [ "$BUILD" -eq 1 ]; then
    ROOT="$(git rev-parse --show-toplevel)"
    "$DOCKER" build -f "$ROOT/docker/batch.Dockerfile" \
        --build-arg "BUILD_ID=$(git rev-parse --short HEAD)" -t "$IMAGE" "$ROOT" || exit 2
fi

"$DOCKER" run --rm --network none --cpus "$CPUS" --memory "$MEMORY" \
    --user "$(id -u):$(id -g)" \
    -v "$GIT_COMMON:/repo.git:ro" -v "$OUT:/out" \
    "$IMAGE" "${PASS[@]}" --cpus "$CPUS"
rc=$?

echo "exit code: $rc"
echo "$OUT"
exit "$rc"

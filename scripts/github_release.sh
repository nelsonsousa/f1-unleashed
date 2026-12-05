#!/usr/bin/env bash
# Usage: scripts/github_release.sh [--dry-run] [--notes-file FILE] <tag>
# Creates the GitHub release for a pushed tag with your own gh login. A tag on main is a
# release, a tag only on next is a pre-release, any other tag is refused. Notes are the
# tag message (annotated tag) or the commit message (lightweight tag). Safe to re-run.
set -euo pipefail

REPO=nelsonsousa/f1-unleashed

usage() {
    echo "Usage: scripts/github_release.sh [--dry-run] [--notes-file FILE] <tag>" >&2
    exit 2
}

die() {
    echo "error: $*" >&2
    exit 1
}

DRY_RUN=0
NOTES=""
TAG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --notes-file) [ $# -ge 2 ] || usage; NOTES=$2; shift ;;
        -*) usage ;;
        *) [ -z "$TAG" ] || usage; TAG=$1 ;;
    esac
    shift
done
[ -n "$TAG" ] || usage

ROOT=$(cd "$(dirname "$0")/.." && pwd)
git -C "$ROOT" rev-parse -q --verify "refs/tags/$TAG" >/dev/null || die "no such tag here: $TAG"
command -v gh >/dev/null || die "gh is not installed"
[ -z "$NOTES" ] || [ -r "$NOTES" ] || die "cannot read notes file: $NOTES"

on_branch() {
    local status
    status=$(gh api "repos/$REPO/compare/$1...$TAG" --jq .status) \
        || die "cannot compare $TAG with $1 on GitHub: are the tag and branch pushed, and is gh logged in?"
    [ "$status" = identical ] || [ "$status" = behind ]
}

PRERELEASE=""
if ! on_branch main; then
    on_branch next || die "$TAG is not on the public branches main or next"
    PRERELEASE=--prerelease
fi

if URL=$(gh release view "$TAG" --repo "$REPO" --json url --jq .url 2>/dev/null); then
    echo "Release $TAG already exists, nothing to do: $URL"
    echo "To change its notes: gh release edit $TAG --repo $REPO --notes-file FILE"
    exit 0
fi

if [ -z "$NOTES" ]; then
    NOTES=$(mktemp "${TMPDIR:-/tmp}/github_release.XXXXXX")
    trap 'rm -f "$NOTES"' EXIT
    git -C "$ROOT" for-each-ref --format='%(contents:subject)%0a%0a%(contents:body)' "refs/tags/$TAG" \
        | grep -v -E '^(Co-Authored-By|Claude-Session):' \
        | awk 'NF { while (blank > 0) { print ""; blank-- } print; seen = 1; next } seen { blank++ }' > "$NOTES"
fi

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run, nothing created."
    echo "Repository: $REPO"
    echo "Release: $TAG${PRERELEASE:+ (pre-release)}"
    echo "Notes:"
    cat "$NOTES"
    exit 0
fi

gh release create "$TAG" --repo "$REPO" --verify-tag --title "$TAG" --notes-file "$NOTES" ${PRERELEASE:+"$PRERELEASE"}

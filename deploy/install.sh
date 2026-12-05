#!/usr/bin/env bash
# Usage: ./deploy/install.sh [--user NAME] [--password PASS]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HTPASSWD_FILE="/etc/nginx/.htpasswd-f1unleashed"
NGINX_CONF_SRC="$SCRIPT_DIR/nginx-f1unleashed.conf"

BASIC_AUTH_USER=""
BASIC_AUTH_PASSWORD=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --user)
            BASIC_AUTH_USER="$2"
            shift 2
            ;;
        --password)
            BASIC_AUTH_PASSWORD="$2"
            shift 2
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [[ $EUID -ne 0 ]]; then
    SUDO="sudo"
else
    SUDO=""
fi

echo "== 1. Installing nginx and htpasswd tooling =="

if command -v dnf >/dev/null 2>&1; then
    $SUDO dnf install -y nginx httpd-tools
elif command -v apt-get >/dev/null 2>&1; then
    $SUDO apt-get update
    $SUDO apt-get install -y nginx apache2-utils
else
    echo "No supported package manager found (need dnf or apt-get)." >&2
    exit 1
fi

if ! command -v htpasswd >/dev/null 2>&1; then
    echo "htpasswd not found after install, aborting." >&2
    exit 1
fi

echo "== 2. Generating the Basic Auth password file =="

if [[ -z "$BASIC_AUTH_USER" ]]; then
    read -r -p "Basic Auth username: " BASIC_AUTH_USER
fi
if [[ -z "$BASIC_AUTH_USER" ]]; then
    echo "Username cannot be empty." >&2
    exit 1
fi

if [[ -z "$BASIC_AUTH_PASSWORD" ]]; then
    read -r -s -p "Basic Auth password: " BASIC_AUTH_PASSWORD
    echo
    read -r -s -p "Confirm password: " BASIC_AUTH_PASSWORD_CONFIRM
    echo
    if [[ "$BASIC_AUTH_PASSWORD" != "$BASIC_AUTH_PASSWORD_CONFIRM" ]]; then
        echo "Passwords did not match." >&2
        exit 1
    fi
fi
if [[ -z "$BASIC_AUTH_PASSWORD" ]]; then
    echo "Password cannot be empty." >&2
    exit 1
fi

$SUDO htpasswd -bc "$HTPASSWD_FILE" "$BASIC_AUTH_USER" "$BASIC_AUTH_PASSWORD"
unset BASIC_AUTH_PASSWORD BASIC_AUTH_PASSWORD_CONFIRM

echo "== 3. Installing the nginx config =="

if [[ ! -f "$NGINX_CONF_SRC" ]]; then
    echo "Expected config not found: $NGINX_CONF_SRC" >&2
    exit 1
fi

if [[ -d /etc/nginx/conf.d ]]; then
    NGINX_CONF_DST="/etc/nginx/conf.d/f1unleashed.conf"
else
    echo "No /etc/nginx/conf.d found: this script assumes that layout." >&2
    echo "See deploy/README.md for the Debian sites-available/sites-enabled alternative." >&2
    exit 1
fi

$SUDO cp "$NGINX_CONF_SRC" "$NGINX_CONF_DST"

echo "== 4. Validating and starting nginx =="

if ! $SUDO nginx -t; then
    echo "nginx -t failed: fix the config before continuing. Aborting." >&2
    exit 1
fi

$SUDO systemctl enable --now nginx
$SUDO systemctl reload nginx || true

echo "== 5. Preparing instance.env =="

cd "$APP_ROOT"

if [[ ! -f instance.env ]]; then
    cp instance.env.example instance.env
    echo "Created instance.env from instance.env.example."
    echo "Review it and set F1UNLEASHED_DATA_HOME (and PORT, if needed) before relying on this instance."
else
    echo "instance.env already exists, leaving it as-is."
fi

echo "== 6. Starting the app =="

./f1unleashed.sh start

cat <<SUMMARY

== Setup complete ==

nginx:        listening on port 80, proxying to 127.0.0.1:1950 with Basic Auth
Basic Auth:   user '$BASIC_AUTH_USER', password file at $HTPASSWD_FILE
Access log:   /var/log/nginx/f1unleashed.access.log
Error log:    /var/log/nginx/f1unleashed.error.log
App:          started via ./f1unleashed.sh start (check status with ./f1unleashed.sh status)

Reminder: in the EC2 security group, open port 80 publicly and keep port
1950 closed to the outside world (the app should only be reachable via
nginx).
SUMMARY

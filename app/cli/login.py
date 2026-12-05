#!/usr/bin/env python3
"""Login."""

import json
import logging
import os
import sys
import threading
from pathlib import Path

from app import settings

AUTH_DATA_DIR = settings.DATA_HOME
AUTH_DATA_FILE = AUTH_DATA_DIR / "f1auth.json"
WEBKIT_STORAGE_DIR = AUTH_DATA_DIR / "webkit_profile"

_LOG_DIR = settings.LOG_HOME
logger = logging.getLogger("f1u.login")


def _setup_logging() -> None:
    logger.setLevel(logging.INFO)
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(_LOG_DIR / "login.log")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)


def _write_secure(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    try:
        path.chmod(0o600)
    except OSError:
        pass


class F1LoginHandler:
    def __init__(self):
        self.token = None
        self.window = None

    def on_cookie_received(self, cookie_value: str):
        logger.info("Token received (length %d)", len(cookie_value))
        self.token = cookie_value
        self.save_token(cookie_value)

        if self.window:
            threading.Timer(1.0, self._destroy_window).start()

    def _destroy_window(self):
        if self.window:
            self.window.destroy()

    def save_token(self, token: str):
        """Save token."""
        try:
            import urllib.parse
            if '%' in token:
                token = urllib.parse.unquote(token)

            cookie_data = json.loads(token)
            subscription_token = cookie_data.get("data", {}).get("subscriptionToken")

            if subscription_token:
                _write_secure(AUTH_DATA_FILE, {"subscription_token": subscription_token})
                logger.info("Token saved to %s", AUTH_DATA_FILE)
                logger.info("Authentication is ready to use")
            else:
                logger.warning("No subscription token found in cookie")
                logger.warning("Raw cookie saved for debugging")
                _write_secure(AUTH_DATA_FILE, {"raw_cookie": token})
        except json.JSONDecodeError as e:
            logger.error("Error parsing cookie JSON: %s", e)
            _write_secure(AUTH_DATA_FILE, {"raw_cookie": token})
        except Exception as e:
            logger.error("Error saving token: %s", e)

    def run(self):
        """Run."""
        try:
            import webview
        except ImportError:
            logger.error("pywebview not installed")
            logger.error("Install it with: pip install pywebview")
            sys.exit(1)

        js_code = """
        function getCookie(name) {
            return (name = (document.cookie + ';').match(new RegExp(name + '=.*;'))) && name[0].split(/=|;/)[1];
        }

        var previousCookie = "";
        var checkInterval = setInterval(() => {
            let cookie = getCookie('login-session');
            if (cookie && previousCookie !== cookie) {
                previousCookie = cookie;
                pywebview.api.on_cookie_received(cookie);

                document.body.insertAdjacentHTML('afterbegin',
                    '<div style="background: #00d700; color: black; padding: 20px; text-align: center; font-size: 18px; font-weight: bold;">' +
                    'Login Complete! You can close this window.</div>'
                );
                clearInterval(checkInterval);
            }
        }, 1000);
        """

        logger.info("Opening F1 login page")
        logger.info("Please log in with your F1 account credentials")

        self.window = webview.create_window(
            "Login to Formula 1",
            "https://account.formula1.com/#/en/login",
            width=1024,
            height=768,
            js_api=self,
        )

        def on_loaded():
            if self.window:
                self.window.evaluate_js(js_code)

        self.window.events.loaded += on_loaded

        logger.info("webview.start() entered")
        WEBKIT_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        webview.start(private_mode=False, storage_path=str(WEBKIT_STORAGE_DIR))
        logger.info("webview.start() returned (token captured: %s)", bool(self.token))

        if self.token:
            logger.info("Login successful")
            return True
        logger.info("Login cancelled or failed")
        return False


def main():
    """Main."""
    _setup_logging()
    logger.info("=== F1 Archive login started (pid %d) ===", os.getpid())

    handler = F1LoginHandler()
    success = handler.run()

    logger.info("Exiting with status %d", 0 if success else 1)

    logging.shutdown()
    os._exit(0 if success else 1)


if __name__ == "__main__":
    main()

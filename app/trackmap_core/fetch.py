"""Fetch."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ALLOWED_HOSTS = ("www.fia.com", "fia.com")
MAX_BYTES = 50 * 1024 * 1024
MAX_REDIRECTS = 3
TIMEOUT_S = 120
_SHA256 = re.compile(r"[0-9a-f]{64}")


class DownloadError(RuntimeError):
    """Download error."""


def check_url(url: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443) or "\\" in url):
        raise ValueError(f"refusing track document URL {url!r}")


def _get(url: str, dest: str) -> str:
    """Get."""
    try:
        result = subprocess.run(
            ["curl", "-sS", "--fail", "--globoff", "--proto", "=https", "--max-filesize", str(MAX_BYTES),
             "--max-time", str(TIMEOUT_S), "-o", dest, "-w", "%{redirect_url}", "--", url],
            capture_output=True, timeout=TIMEOUT_S + 10, check=False)
    except subprocess.TimeoutExpired as exc:
        raise DownloadError(f"curl timed out downloading {url}") from exc
    if result.returncode != 0:
        raise DownloadError(f"curl failed (exit {result.returncode}) downloading {url}: "
                           f"{result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace").strip()


def _digest(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fetch_document(url: str, sha256: str, directory: Path) -> Path:
    check_url(url)
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise ValueError("track document hash is not a SHA-256")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"fia_doc_{sha256[:16]}.pdf"
    if dest.is_file() and _digest(dest) == sha256:
        return dest
    fd, tmp = tempfile.mkstemp(prefix="fia_doc_", suffix=".part", dir=directory)
    os.close(fd)
    try:
        target = url
        for _ in range(MAX_REDIRECTS + 1):
            check_url(target)
            logger.info("FIA request: GET %s", target)
            redirect = _get(target, tmp)
            if not redirect:
                break
            target = redirect
        else:
            raise RuntimeError(f"too many redirects downloading {url}")
        if os.path.getsize(tmp) > MAX_BYTES:
            raise RuntimeError(f"track document over {MAX_BYTES} bytes: {url}")
        if _digest(tmp) != sha256:
            raise RuntimeError(f"track document differs from the one the DS built from: {url}")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return dest

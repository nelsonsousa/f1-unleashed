"""Team radio."""

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

import aiohttp

logger = logging.getLogger(__name__)

_HEADERS = {"User-Agent": "F1-Timing-App/1.0"}


def extract_captures(data: Any) -> list[dict]:
    if not isinstance(data, dict):
        return []
    caps = data.get("Captures")
    if isinstance(caps, list):
        items = caps
    elif isinstance(caps, dict):
        items = list(caps.values())
    else:
        return []
    return [c for c in items if isinstance(c, dict) and c.get("Path")]


def clip_url(static_path: str, capture_path: str) -> str:
    from app.services.livetiming_fetcher import _livetiming_base_url
    return f"{_livetiming_base_url()}/{(static_path or '').strip('/')}/{capture_path.lstrip('/')}"


def clip_dest(cache_path: Path, capture_path: str) -> Optional[Path]:
    """Clip dest."""
    dest = (cache_path / capture_path.lstrip("/")).resolve()
    if not dest.is_relative_to(cache_path.resolve()):
        logger.warning("team radio: skipping capture with out-of-cache Path %r", capture_path)
        return None
    return dest


async def download_clip(session: aiohttp.ClientSession, url: str, dest: Path) -> bool:
    """Download clip."""
    if dest.exists() and dest.stat().st_size > 0:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        async with session.get(url) as resp:
            if resp.status != 200:
                logger.warning(f"team radio HTTP {resp.status} for {url}")
                return False
            body = await resp.read()
        if not body:
            return False
        tmp.write_bytes(body)
        tmp.rename(dest)
        return True
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
        logger.warning(f"team radio download failed {url}: {e}")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


async def download_captures(cache_path: Path, static_path: str, captures: list[dict],
                            session: Optional[aiohttp.ClientSession] = None,
                            concurrency: int = 4) -> int:
    """Download captures."""
    if not static_path or not captures:
        return 0
    own = session is None
    if own:
        session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=60), headers=_HEADERS)
    sem = asyncio.Semaphore(concurrency)
    count = 0

    async def _one(cap: dict) -> None:
        nonlocal count
        path = cap.get("Path")
        if not path:
            return
        dest = clip_dest(cache_path, path)
        if dest is None:
            return
        async with sem:
            if await download_clip(session, clip_url(static_path, path), dest):
                count += 1

    try:
        await asyncio.gather(*(_one(c) for c in captures))
    finally:
        if own:
            await session.close()
    return count

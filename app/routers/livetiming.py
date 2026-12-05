"""Livetiming."""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

from app import analysis, settings
from app.services.live_capture import live_capture
from app.services.livetiming_fetcher import livetiming_fetcher
from app.processing.session import session_manager

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/livetiming", tags=["livetiming"])


class SessionFetchRequest(BaseModel):
    year: int
    meeting_name: str
    session_type: str
    force: bool = False
    meeting_key: Optional[int] = None


class SessionFetchResponse(BaseModel):
    success: bool
    message: str
    cache_path: Optional[str] = None


class CachedSessionResponse(BaseModel):
    name: str
    path: str
    year: Optional[str] = None
    event: Optional[str] = None
    meeting: Optional[str] = None
    location: Optional[str] = None
    session: Optional[str] = None
    session_type: Optional[str] = None
    session_key: Optional[str] = None
    size_mb: Optional[float] = None
    modified: Optional[str] = None
    has_jsonl: Optional[bool] = None
    has_audio: Optional[bool] = None
    data_status: Optional[str] = None
    audio_status: Optional[str] = None
    weather_status: Optional[str] = None


@router.get("/cached", response_model=list[CachedSessionResponse])
async def get_cached_sessions():
    """Get cached sessions."""
    sessions = livetiming_fetcher.get_cached_sessions()
    return [CachedSessionResponse(**s) for s in sessions]


@router.post("/fetch", response_model=SessionFetchResponse)
async def fetch_session(request: SessionFetchRequest):
    """Fetch session."""
    try:
        result = await livetiming_fetcher.get_session_by_name(
            request.year, request.meeting_name, request.session_type,
            meeting_key=request.meeting_key,
        )

        if not result:
            raise HTTPException(
                status_code=404,
                detail=f"Session not found: {request.year} {request.meeting_name} {request.session_type}",
            )

        meeting, session = result

        if not request.force and livetiming_fetcher.is_session_cached(
            request.year, meeting, session
        ):
            cache_dir = livetiming_fetcher._get_session_cache_dir(
                request.year, meeting, session
            )
            return SessionFetchResponse(
                success=True,
                message=f"Session already cached",
                cache_path=str(cache_dir),
            )

        cache_path = await livetiming_fetcher.fetch_session(
            request.year, meeting, session, request.force
        )

        return SessionFetchResponse(
            success=True,
            message=f"Successfully downloaded {meeting.location} {session.name}",
            cache_path=str(cache_path),
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch session: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/teamradio/{session_name}/{filename}")
async def get_team_radio(session_name: str, filename: str):
    """Get team radio."""
    if "/" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Bad filename")
    session_path = session_manager._find_session_path(session_name)
    if not session_path or not session_path.exists():
        raise HTTPException(status_code=404, detail="Session not found")
    clip = session_path / "TeamRadio" / filename
    if not clip.exists():
        raise HTTPException(status_code=404, detail="Clip not found")
    return FileResponse(str(clip), media_type="audio/mpeg", filename=filename)


def _ordered_audio_segments(session_path) -> list:
    """Ordered audio segments."""
    segs = sorted(session_path.glob("commentary.[0-9][0-9][0-9].aac"))
    current = session_path / "commentary.aac"
    if current.exists():
        segs.append(current)
    return segs


def _build_concat_aac(session_path, segments):
    """Build concat aac."""
    import subprocess
    out = session_path / "_combined.aac"
    try:
        newest = max(s.stat().st_mtime for s in segments)
        if out.exists() and out.stat().st_size > 0 and out.stat().st_mtime >= newest:
            return out
        list_path = session_path / "_combined.concat.txt"
        list_path.write_text(
            "".join(f"file '{s.resolve()}'\n" for s in segments)
        )
        try:
            r = subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "concat", "-safe", "0", "-i", str(list_path),
                 "-c", "copy", str(out)],
                capture_output=True, text=True, timeout=120,
            )
        finally:
            list_path.unlink(missing_ok=True)
        if r.returncode == 0 and out.exists() and out.stat().st_size > 0:
            return out
        logger.warning("concat AAC build failed (rc=%s) for %s: %s",
                       r.returncode, session_path.name, (r.stderr or "")[:200])
    except Exception:
        logger.exception("concat AAC build error for %s", session_path.name)
    return None


def _probe_total_duration(segments) -> float:
    """Probe total duration."""
    import subprocess
    total = 0.0
    for seg in segments:
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error",
                 "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1",
                 str(seg)],
                capture_output=True, text=True, timeout=10,
            )
            total += float(out.stdout.strip() or 0)
        except Exception:
            pass
    return total


_AUDIO_MAX_CHUNK = 8 * 1024 * 1024


def _iter_file_bytes(path, chunk: int = 1024 * 1024):
    """Iter file bytes."""
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            yield b


def _iter_segments_bytes(segments, chunk: int = 1024 * 1024):
    """Iter segments bytes."""
    for seg in segments:
        yield from _iter_file_bytes(seg, chunk)


def _serve_audio_range(path, request: Request) -> Response:
    """Serve audio range."""
    file_size = path.stat().st_size
    range_header = request.headers.get("range")
    if not range_header:
        return StreamingResponse(
            _iter_file_bytes(path), media_type="audio/aac",
            headers={"Accept-Ranges": "bytes"})
    m = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
    if not m:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else file_size - 1
    if start >= file_size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
    end = min(end, file_size - 1, start + _AUDIO_MAX_CHUNK - 1)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(end - start + 1)
    return Response(content=data, status_code=206, media_type="audio/aac",
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{file_size}",
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(len(data)),
                    })


def _serve_concat_range(segments, request: Request) -> Response:
    """Serve concat range."""
    sizes = [s.stat().st_size for s in segments]
    total = sum(sizes)
    starts, acc = [], 0
    for sz in sizes:
        starts.append(acc)
        acc += sz
    range_header = request.headers.get("range")
    if not range_header:
        return StreamingResponse(
            _iter_segments_bytes(segments), media_type="audio/aac",
            headers={"Accept-Ranges": "bytes"})
    m = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
    if not m:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else total - 1
    if start >= total:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
    end = min(end, total - 1, start + _AUDIO_MAX_CHUNK - 1)
    out = bytearray()
    for seg, seg_start, sz in zip(segments, starts, sizes):
        seg_end = seg_start + sz
        if seg_end <= start or seg_start > end:
            continue
        rs = max(start, seg_start) - seg_start
        re_end = min(end, seg_end - 1) - seg_start
        with open(seg, "rb") as f:
            f.seek(rs)
            out += f.read(re_end - rs + 1)
    return Response(content=bytes(out), status_code=206, media_type="audio/aac",
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{total}",
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(len(out)),
                    })


def _range_start(request: Request) -> Optional[int]:
    m = re.match(r"bytes=(\d+)-", (request.headers.get("range") or "").strip())
    return int(m.group(1)) if m else None


def _segments_total(segments) -> int:
    total = 0
    for s in segments:
        try:
            total += s.stat().st_size
        except OSError:
            pass
    return total


async def _hold_until_bytes(request: Request, session_path, segments, start: int, wait: float):
    loop = asyncio.get_event_loop()
    deadline = loop.time() + wait
    while _segments_total(segments) <= start and loop.time() < deadline:
        if await request.is_disconnected():
            break
        await asyncio.sleep(0.05)
        segments = _ordered_audio_segments(session_path) or segments
    return segments


@router.get("/audio/{session_name:path}")
async def get_audio(session_name: str, request: Request):
    """Get audio."""
    session_path = session_manager._find_session_path(session_name)
    if not session_path or not session_path.exists():
        raise HTTPException(status_code=404, detail="Session not found")

    segments = _ordered_audio_segments(session_path)
    if not segments:
        raise HTTPException(status_code=404, detail="No audio file found for session")

    is_live = live_capture.is_capturing_path(session_path)

    if request.query_params.get("seekable"):
        try:
            wait = min(float(settings.get("livetimingFetch.audioLongPollMaxSeconds", 30.0)),
                       max(0.0, float(request.query_params.get("wait", "0") or 0)))
        except (TypeError, ValueError):
            wait = 0.0
        start = _range_start(request)
        if wait > 0 and is_live and start is not None:
            segments = await _hold_until_bytes(request, session_path, segments, start, wait)
        if len(segments) == 1:
            return await asyncio.to_thread(_serve_audio_range, segments[0], request)
        return await asyncio.to_thread(_serve_concat_range, segments, request)

    if is_live:
        segments = segments[-1:]

    try:
        start_t = max(0, int(request.query_params.get("t", "0") or 0))
    except (TypeError, ValueError):
        start_t = 0

    if not is_live and len(segments) == 1 and start_t == 0:
        return FileResponse(
            path=str(segments[0]),
            media_type="audio/aac",
            filename="commentary.aac",
        )

    if not is_live and len(segments) > 1 and start_t == 0:
        combined = await asyncio.to_thread(_build_concat_aac, session_path, segments)
        if combined:
            return FileResponse(
                path=str(combined),
                media_type="audio/aac",
                filename="commentary.aac",
            )

    chunk_size = int(settings.get("livetimingFetch.audioChunkBytes", 16 * 1024))
    idle_timeout = float(settings.get("livetimingFetch.audioIdleTimeoutSeconds", 60.0))

    seek_byte_initial = 0
    seek_segment_index = 0
    if start_t > 0:
        total_bytes = sum(s.stat().st_size for s in segments if s.exists())
        total_secs = None
        if is_live:
            info_file = session_path / "audio_info.json"
            if info_file.exists():
                try:
                    info = json.loads(info_file.read_text())
                    start_utc_str = info.get("start_utc")
                    if start_utc_str:
                        start_dt = datetime.fromisoformat(
                            start_utc_str.replace("Z", "+00:00")
                        )
                        total_secs = (datetime.now(timezone.utc) - start_dt).total_seconds()
                except Exception:
                    pass
        else:
            total_secs = await asyncio.to_thread(_probe_total_duration, segments)
            if not total_secs or total_secs <= 0:
                total_secs = None
        if total_secs and total_secs > 0 and total_bytes > 0:
            byterate = total_bytes / total_secs
            seek_byte_target = int(start_t * byterate)
            acc = 0
            for i, seg in enumerate(segments):
                seg_size = seg.stat().st_size
                if acc + seg_size > seek_byte_target:
                    seek_segment_index = i
                    seek_byte_initial = seek_byte_target - acc
                    break
                acc += seg_size

    async def serve_audio():
        loop = asyncio.get_event_loop()
        rotated = segments[:-1] if is_live else segments
        for i, seg in enumerate(rotated):
            if i < seek_segment_index:
                continue
            try:
                with open(seg, "rb") as f:
                    if i == seek_segment_index and seek_byte_initial:
                        f.seek(seek_byte_initial)
                    while True:
                        if await request.is_disconnected():
                            return
                        chunk = f.read(chunk_size)
                        if not chunk:
                            break
                        yield chunk
            except Exception:
                continue

        if not is_live:
            return

        live_seg = segments[-1]
        if seek_segment_index == len(segments) - 1 and seek_byte_initial:
            seek_byte = seek_byte_initial
        else:
            seek_byte, _ = live_capture.get_live_stream_position(session_path)
        idle_start: Optional[float] = None
        with open(live_seg, "rb") as f:
            f.seek(seek_byte)
            while True:
                if await request.is_disconnected():
                    return
                chunk = f.read(chunk_size)
                if chunk:
                    idle_start = None
                    yield chunk
                    continue
                if not live_capture.is_capturing_path(session_path):
                    return
                now = loop.time()
                if idle_start is None:
                    idle_start = now
                elif now - idle_start > idle_timeout:
                    return
                await asyncio.sleep(0.5)

    return StreamingResponse(
        serve_audio(),
        media_type="audio/aac",
        headers={"Cache-Control": "no-cache, no-store"},
    )


@router.get("/analysis/pecking_order/{session_name:path}")
async def get_pecking_order(session_name: str):
    """Get pecking order."""
    session_path = session_manager._find_session_path(session_name)
    if not session_path or not session_path.exists():
        raise HTTPException(status_code=404, detail="Session not found")

    if not analysis.runs_here():
        raise HTTPException(status_code=404, detail="Not available in the app")
    from app.processing import analysis_store
    from app.analysis.pecking_order import find_prior_session

    prior = find_prior_session(session_path)
    if prior:
        po = analysis_store.load(prior, "pecking_order")
        if po:
            return po
    raise HTTPException(status_code=404, detail="No pecking order available")


@router.get("/analysis/pit_loss_estimate/{session_name:path}")
async def get_pit_loss_estimate(session_name: str):
    """Get pit loss estimate."""
    session_path = session_manager._find_session_path(session_name)
    if not session_path or not session_path.exists():
        raise HTTPException(status_code=404, detail="Session not found")

    if not analysis.runs_here():
        raise HTTPException(status_code=404, detail="Not available in the app")
    from app.processing import analysis_store
    from app.analysis.pit_loss_estimate import find_prior_session

    prior = find_prior_session(session_path)
    if prior:
        est = analysis_store.load(prior, "pit_loss_estimate")
        if est:
            return est
    raise HTTPException(status_code=404, detail="No pit-loss estimate available")


@router.delete("/cached/{session_name:path}")
async def delete_cached_session(session_name: str):
    """Delete cached session."""
    import shutil

    cache_path = livetiming_fetcher.find_cached_session_path(session_name)
    if not cache_path or not cache_path.exists():
        raise HTTPException(status_code=404, detail="Cached session not found")

    try:
        shutil.rmtree(cache_path)
        return {"success": True, "message": f"Deleted {session_name}"}
    except Exception as e:
        logger.error(f"Failed to delete cached session: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/open-cache-folder")
def open_cache_folder():
    """Open cache folder."""
    import subprocess
    import sys
    from app.config import CACHE_DIR

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = str(CACHE_DIR)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif sys.platform == "win32":
            subprocess.Popen(["explorer", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return {"success": True, "path": path}
    except Exception as e:
        logger.error(f"Failed to open cache folder: {e}")
        raise HTTPException(status_code=500, detail=str(e))

"""Audio pdt tracker."""

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import requests

from app import settings

logger = logging.getLogger(__name__)

def _pdt_num(key: str, default):
    """Pdt num."""
    val = settings.get(f"audioPdtTracker.{key}", default)
    try:
        return type(default)(val) if val is not None else default
    except (TypeError, ValueError):
        return default

_PDT_MAP_MAX_LINES = 500
_PDT_MAP_TRIM_EVERY = 200
SAMPLE_RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000,
                22050, 16000, 12000, 11025, 8000, 7350]

_OPEN_RE = re.compile(r"Opening '([^']+)' for reading")
_SEG_EXT = (".aac", ".ts", ".m4s", ".mp4")

def _iso_z(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"

def _parse_pdt(raw: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None) - dt.utcoffset()
    return dt

def _count_adts_frames(data: bytes, start: int = 0):
    """Count adts frames."""
    n = len(data)
    i = start
    frames = 0
    sr = 0
    consumed = start
    while i + 7 <= n:
        if data[i] != 0xFF or (data[i + 1] & 0xF0) != 0xF0:
            j = data.find(0xFF, i + 1)
            if j == -1:
                break
            i = j
            continue
        frame_len = ((data[i + 3] & 0x03) << 11) | (data[i + 4] << 3) | (data[i + 5] >> 5)
        if frame_len < 7:
            i += 1
            continue
        if i + frame_len > n:
            break
        if not sr:
            idx = (data[i + 2] >> 2) & 0x0F
            sr = SAMPLE_RATES[idx] if idx < len(SAMPLE_RATES) else 0
        frames += 1
        i += frame_len
        consumed = i
    return frames, consumed, sr

class PdtTracker(threading.Thread):

    _gate = None
    _pending_anchor = None

    def __init__(self, master_url: str, cache_path: Path,
                 stream_lag_fn: Optional[Callable[[], float]] = None,
                 gate=None):
        super().__init__(daemon=True, name=f"PdtTracker({cache_path.name})")
        self.master_url = master_url
        self.cache_path = Path(cache_path)
        self._stream_lag_fn = stream_lag_fn
        self._gate = gate
        self._pending_anchor: Optional[tuple] = None
        self._stop_evt = threading.Event()
        self._sub_url: Optional[str] = None
        self._base = ""
        self._last_success_ts = time.time()
        self._t0 = time.time()
        self._ff_log = self.cache_path / "audio_ffmpeg.log"
        self._pdt_map: dict[str, dict] = {}

        self._anchored = False
        self._start_seq: Optional[int] = None
        self._ledger: list[dict] = []
        self._ledger_seqs: set[int] = set()
        self._file_off = 0
        self._file_frames = 0
        self._file_sr = 0
        self._anchor_max: Optional[datetime] = None
        self._byte0_pdt: Optional[datetime] = None

    def stop(self) -> None:
        self._stop_evt.set()

    def _resolve_sub_playlist(self) -> Optional[str]:
        try:
            resp = requests.get(self.master_url, timeout=_pdt_num("requestTimeoutSeconds", 5))
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning(f"PdtTracker: master playlist fetch failed: {e}")
            return None
        text = resp.text
        if "#EXTINF" in text:
            return self.master_url
        base = self.master_url.rsplit("/", 1)[0] + "/"
        sub = None
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                sub = line
        if not sub:
            return None
        return sub if sub.startswith("http") else (base + sub)

    def _parse_media_playlist(self, text: str):
        """Parse media playlist."""
        media_seq = 0
        out = []
        pend_pdt = None
        pend_dur = None
        disc = False
        last_pdt = None
        last_dur = 0.0
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                try:
                    media_seq = int(line.split(":", 1)[1])
                except ValueError:
                    pass
            elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
                pend_pdt = _parse_pdt(line.split(":", 1)[1])
            elif line.startswith("#EXT-X-DISCONTINUITY") and not line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
                disc = True
            elif line.startswith("#EXTINF:"):
                try:
                    pend_dur = float(line.split(":", 1)[1].split(",")[0])
                except ValueError:
                    pend_dur = None
            elif line and not line.startswith("#"):
                pdt = pend_pdt
                if pdt is None and last_pdt is not None:
                    pdt = last_pdt + timedelta(seconds=last_dur)
                dur = pend_dur if pend_dur is not None else 0.0
                uri = line.rsplit("/", 1)[-1].split("?")[0]
                out.append({"seq": media_seq + len(out), "uri": uri,
                            "pdt": pdt, "dur": dur, "disc": disc})
                if pdt is not None:
                    last_pdt, last_dur = pdt, dur
                pend_pdt = None
                pend_dur = None
                disc = False
        return out

    def _update_file_frames(self) -> None:
        f = self.cache_path / "commentary.aac"
        try:
            if f.stat().st_size <= self._file_off:
                return
            with open(f, "rb") as fh:
                fh.seek(self._file_off)
                data = fh.read()
        except OSError:
            return
        frames, consumed, sr = _count_adts_frames(data, 0)
        self._file_frames += frames
        self._file_off += consumed
        if sr and not self._file_sr:
            self._file_sr = sr

    def _ffmpeg_first_segment(self) -> Optional[str]:
        """Ffmpeg first segment."""
        try:
            txt = self._ff_log.read_text(errors="ignore")
        except OSError:
            return None
        for m in _OPEN_RE.finditer(txt):
            base = m.group(1).rsplit("/", 1)[-1].split("?")[0]
            if base.endswith(_SEG_EXT) and not base.endswith(".m3u8"):
                return base
        return None

    def _anchor_from_ffmpeg(self) -> bool:
        """Anchor from ffmpeg."""
        first = self._ffmpeg_first_segment()
        if not first:
            return False
        seg = self._pdt_map.get(first)
        if not seg or seg["pdt"] is None:
            return False
        self._start_seq = seg["seq"]
        self._anchored = True
        logger.info(f"PdtTracker: anchored byte-0 to ffmpeg's first segment "
                    f"{first} pdt={_iso_z(seg['pdt'])}")
        self._write_anchor(seg["pdt"], method="ffmpeg-first-segment")
        return True

    def _anchor_from_segs3(self, segs: list) -> bool:
        """Anchor from segs3."""
        live_start_index = _pdt_num("liveStartIndex", 3)
        if len([s for s in segs if s["pdt"] is not None]) < live_start_index:
            return False
        start = segs[-live_start_index]
        if start["pdt"] is None:
            return False
        self._start_seq = start["seq"]
        self._anchored = True
        logger.warning(f"PdtTracker: ffmpeg log unavailable — fell back to segs[-3] "
                       f"seq={start['seq']} pdt={_iso_z(start['pdt'])}")
        self._write_anchor(start["pdt"], method="segs3-fallback")
        return True

    def _extend_ledger(self, segs: list) -> None:
        if self._start_seq is None:
            return
        changed = False
        for s in segs:
            if s["seq"] < self._start_seq or s["seq"] in self._ledger_seqs or s["pdt"] is None:
                continue
            self._ledger.append({"seq": s["seq"], "pdt": _iso_z(s["pdt"]),
                                 "dur": s["dur"], "disc": s["disc"],
                                 "wall_ms": int(time.time() * 1000)})
            self._ledger_seqs.add(s["seq"])
            changed = True
            if s["disc"] and s["seq"] > self._start_seq:
                logger.warning(f"PdtTracker: discontinuity at seq={s['seq']} — "
                               "linear anchor may drift across it (piecewise map TODO).")
        if changed:
            self._write_ledger()

    def _fallback_anchor(self, segs: list) -> None:
        """Fallback anchor."""
        self._update_file_frames()
        if not self._file_sr or self._file_frames <= 0:
            return
        edge = None
        for s in segs:
            if s["pdt"] is not None:
                edge = s["pdt"] + timedelta(seconds=s["dur"])
        if edge is None:
            return
        anchor = edge - timedelta(seconds=self._file_frames * 1024 / self._file_sr)
        if self._anchor_max is not None and anchor <= self._anchor_max:
            return
        self._anchor_max = anchor
        self._write_anchor(anchor, method="edge-duration-fallback")

    def _write_anchor(self, anchor: datetime, method: str) -> None:
        if self._gate is not None and method != "edge-duration-fallback":
            self._pending_anchor = (anchor, method)
            return
        self._store_anchor(anchor, method)

    def _recorded_start(self, stream_start: datetime) -> datetime:
        left = self._gate.onset_s
        for s in self._ledger:
            if left < s["dur"]:
                return _parse_pdt(s["pdt"]) + timedelta(seconds=left)
            left -= s["dur"]
        return stream_start + timedelta(seconds=self._gate.onset_s)

    def _publish(self) -> None:
        if self._gate is None or self._gate.onset_s is None or self._pending_anchor is None:
            return
        anchor, method = self._pending_anchor
        self._pending_anchor = None
        self._store_anchor(self._recorded_start(anchor), method)
        self._write_ledger()

    def _recorded_ledger(self) -> list:
        if self._gate is None:
            return self._ledger
        out = []
        pos = 0.0
        first = self._gate.onset_s
        last = first + self._gate.recorded_s
        for s in self._ledger:
            begin, pos = pos, pos + s["dur"]
            if pos <= first + 1e-6 or begin >= last - 1e-6:
                continue
            if begin < first:
                pdt = _parse_pdt(s["pdt"]) + timedelta(seconds=first - begin)
                s = {**s, "pdt": _iso_z(pdt), "dur": round(pos - first, 6)}
            out.append(s)
        return out

    def _store_anchor(self, anchor: datetime, method: str) -> None:
        info_file = self.cache_path / "audio_info.json"
        try:
            info = json.loads(info_file.read_text()) if info_file.exists() else {}
        except (json.JSONDecodeError, OSError):
            info = {}
        stream_lag_s = 0.0
        if self._stream_lag_fn is not None:
            try:
                stream_lag_s = float(self._stream_lag_fn())
            except Exception as e:
                logger.warning(f"PdtTracker: stream_lag_fn failed: {e}")
                stream_lag_s = 0.0
        corrected = anchor - timedelta(seconds=stream_lag_s)
        self._byte0_pdt = corrected
        info["start_utc"] = _iso_z(corrected)
        info["pdt_anchored"] = True
        info["pdt_method"] = method
        info["pdt_stream_lag_s"] = stream_lag_s
        info["pdt_anchored_at_ms"] = int(time.time() * 1000)
        try:
            info_file.write_text(json.dumps(info, indent=2))
        except OSError as e:
            logger.warning(f"PdtTracker: audio_info.json write failed: {e}")

    def _write_edge(self, segs: list) -> None:
        """Write edge."""
        if self._byte0_pdt is None:
            return
        self._update_file_frames()
        if not self._file_sr or self._file_frames <= 0:
            return
        edge = self._byte0_pdt + timedelta(seconds=self._file_frames * 1024 / self._file_sr)
        try:
            path = self.cache_path / "pdt_map.jsonl"
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"wall_ms": int(time.time() * 1000),
                                    "edge_pdt_utc": _iso_z(edge)}) + "\n")
            self._pdt_writes = getattr(self, "_pdt_writes", 0) + 1
            if self._pdt_writes % _PDT_MAP_TRIM_EVERY == 0:
                with open(path, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                if len(lines) > _PDT_MAP_MAX_LINES:
                    with open(path, "w", encoding="utf-8") as f:
                        f.writelines(lines[-_PDT_MAP_MAX_LINES:])
        except OSError as e:
            logger.warning(f"PdtTracker: pdt_map.jsonl write failed: {e}")

    def _write_ledger(self) -> None:
        if self._gate is not None and self._gate.onset_s is None:
            return
        entries = self._recorded_ledger()
        if self._gate is not None and not entries:
            return
        try:
            (self.cache_path / "pdt_ledger.json").write_text(json.dumps({
                "start_seq": self._start_seq,
                "start_utc": entries[0]["pdt"] if entries else None,
                "segments": entries,
            }, indent=2))
        except OSError as e:
            logger.warning(f"PdtTracker: pdt_ledger.json write failed: {e}")

    def run(self) -> None:
        logger.info(f"PdtTracker started for {self.cache_path.name}")
        for _ in range(_pdt_num("subPlaylistResolveRetries", 6)):
            if self._stop_evt.is_set():
                return
            self._sub_url = self._resolve_sub_playlist()
            if self._sub_url:
                break
            self._stop_evt.wait(2)
        if not self._sub_url:
            logger.warning(f"PdtTracker: gave up resolving sub-playlist for {self.master_url}")
            return
        self._base = self._sub_url.rsplit("/", 1)[0] + "/"

        wait_s = 0.3
        gave_up = False
        while not self._stop_evt.is_set():
            if self._stop_evt.wait(wait_s):
                break
            wait_s = (_pdt_num("steadyPollSeconds", 5.0) if self._anchored
                      else _pdt_num("startPollSeconds", 1.0))

            try:
                resp = requests.get(self._sub_url, timeout=_pdt_num("requestTimeoutSeconds", 5))
                resp.raise_for_status()
            except requests.RequestException as e:
                logger.debug(f"PdtTracker: playlist fetch failed: {type(e).__name__}")
                if time.time() - self._last_success_ts > _pdt_num("playlistFailTimeoutSeconds", 90):
                    logger.warning("PdtTracker: playlist unreachable too long, stopping")
                    return
                continue
            self._last_success_ts = time.time()

            try:
                segs = self._parse_media_playlist(resp.text)
                self._publish()
                self._write_edge(segs)
                if not self._anchored:
                    for s in segs:
                        if s["pdt"] is not None:
                            self._pdt_map[s["uri"]] = s

                if not self._anchored and not gave_up:
                    dt = time.time() - self._t0
                    if self._anchor_from_ffmpeg():
                        self._pdt_map.clear()
                    elif dt > _pdt_num("ffmpegLogTimeoutSeconds", 20.0) and self._anchor_from_segs3(segs):
                        self._pdt_map.clear()
                    elif dt > _pdt_num("startTimeoutSeconds", 60.0):
                        logger.warning("PdtTracker: no PDT available — "
                                       "using edge−duration fallback.")
                        gave_up = True

                if self._anchored:
                    self._extend_ledger(segs)
                    self._publish()
                elif gave_up:
                    self._fallback_anchor(segs)
            except Exception as e:
                logger.warning(f"PdtTracker: poll failed: {e}")

        self._publish()
        if self._gate is not None and self._ledger:
            self._write_ledger()
        logger.info(f"PdtTracker stopped for {self.cache_path.name}")

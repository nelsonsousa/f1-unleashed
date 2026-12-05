import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.processing.file_reader import parse_scheduled_start_utc

ARCHIVE = Path("/workspace/data/archive")
LEAD_S = 600
SILENCE_DB = -80
PROBE_S = 3000
_NUM = re.compile(r"^commentary\.(\d+)\.aac$")
_SIL_START = re.compile(r"silence_start: (-?[\d.]+)")
_SIL_END = re.compile(r"silence_end: ([\d.]+)")


def leading_silence_s(silencedetect_log: str) -> Optional[float]:
    starts = [float(x) for x in _SIL_START.findall(silencedetect_log)]
    ends = [float(x) for x in _SIL_END.findall(silencedetect_log)]
    if not starts or starts[0] > 0.5:
        return 0.0
    if not ends:
        return None
    return ends[0]


def margin_s(anchor: datetime, silence_s: float, scheduled_start: datetime) -> float:
    programme = anchor + timedelta(seconds=silence_s)
    return (programme - (scheduled_start - timedelta(seconds=LEAD_S))).total_seconds()


def first_capture(session_dir: Path):
    numbered = sorted((int(m.group(1)), p) for p in session_dir.iterdir()
                      if (m := _NUM.match(p.name)) and p.stat().st_size > 0)
    if numbered:
        n, p = numbered[0]
        return p, session_dir / f"audio_info.{n:03d}.json"
    p = session_dir / "commentary.aac"
    if p.exists() and p.stat().st_size > 0:
        return p, session_dir / "audio_info.json"
    return None, None


def scheduled_start(cdn_session_dir: Path) -> Optional[datetime]:
    for name in ("live.jsonl", "replay.jsonl"):
        log = cdn_session_dir / name
        if not log.exists():
            continue
        with log.open() as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("Type") == "SessionInfo":
                    return parse_scheduled_start_utc(rec.get("Json") or {})
    return None


def probe_silence(path: Path) -> Optional[float]:
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-t", str(PROBE_S), "-i", str(path),
         "-af", f"silencedetect=noise={SILENCE_DB}dB:d=2", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    return leading_silence_s(out)


def session_dirs(archive: Path):
    audio = archive / "audio"
    return sorted(p for p in audio.glob("*/*/*") if p.is_dir())


def report(archive: Path = ARCHIVE, limit: Optional[int] = None) -> list[dict]:
    rows = []
    for sdir in session_dirs(archive):
        if limit is not None and len(rows) >= limit:
            break
        capture, info_file = first_capture(sdir)
        if capture is None or not info_file.exists():
            continue
        rel = sdir.relative_to(archive / "audio")
        start = scheduled_start(archive / "cdn" / rel)
        if start is None:
            continue
        anchor = datetime.fromisoformat(
            json.loads(info_file.read_text())["start_utc"].replace("Z", "+00:00"))
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        silence = probe_silence(capture)
        rows.append({
            "session": str(rel),
            "leading_silence_s": silence,
            "margin_s": None if silence is None else round(margin_s(anchor, silence, start), 1),
        })
    return rows


def main() -> int:
    if not (ARCHIVE / "audio").is_dir():
        print(f"archive not found at {ARCHIVE}; skipping")
        return 0
    rows = report()
    for r in rows:
        print(json.dumps(r))
    margins = [r["margin_s"] for r in rows if r["margin_s"] is not None]
    if margins:
        print(f"sessions={len(rows)} measured={len(margins)} "
              f"smallest_margin_s={min(margins)} lead_s={LEAD_S}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

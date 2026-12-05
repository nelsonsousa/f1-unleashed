"""Document service."""

import json
import logging
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from app import parse_alerts
from app.config import CACHE_DIR, TMP_DIR
from app.services import event_key_service
from app.services.calendar_service import _load_store as _load_calendar_store
from app.services.calendar_service import event_window
from app.services.circuit_map_match import contains_circuit_map
from app.services.track_map_validator import truncate_to_grand_prix, validate_track_map_pdf

logger = logging.getLogger(__name__)

BASE_URL = "https://www.fia.com"
CHAMPIONSHIP_PATH = "/documents/championships/fia-formula-one-world-championship-14"

TWENTY_FOUR_HOURS = timedelta(hours=24)

_CATALOG_FILE = "document_catalog.json"
_catalog_lock = threading.Lock()

class _DocumentRowParser(HTMLParser):
    """Document row parser."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.docs: list[dict] = []
        self._href = None
        self._in_title = False
        self._in_date = False
        self._title_parts: list[str] = []
        self._date_parts: list[str] = []

    @staticmethod
    def _classes(attrs: dict) -> set[str]:
        return set((attrs.get("class") or "").split())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and self._href is None:
            href = attrs.get("href") or ""
            if href.startswith("/system/files/decision-document/") and href.endswith(".pdf"):
                self._href = href
                self._title_parts = []
                self._date_parts = []
        elif self._href is not None:
            if tag == "div" and "title" in self._classes(attrs):
                self._in_title = True
            elif tag == "span" and "date-display-single" in self._classes(attrs):
                self._in_date = True

    def handle_endtag(self, tag):
        if tag == "div" and self._in_title:
            self._in_title = False
        elif tag == "span" and self._in_date:
            self._in_date = False
        elif tag == "a" and self._href is not None:
            title = "".join(self._title_parts).strip()
            date_text = "".join(self._date_parts).strip()
            if title and date_text:
                self.docs.append({"href": self._href, "title": title, "date": date_text})
            self._href = None
            self._in_title = False
            self._in_date = False

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)
        elif self._in_date:
            self._date_parts.append(data)


class _SeasonOptionParser(HTMLParser):
    """Season option parser."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.seasons: dict[int, str] = {}
        self._value = None
        self._text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "option":
            self._value = dict(attrs).get("value")
            self._text_parts = []

    def handle_endtag(self, tag):
        if tag == "option" and self._value is not None:
            text = "".join(self._text_parts).strip()
            m = re.fullmatch(r"SEASON\s+(\d{4})", text)
            if m:
                self.seasons[int(m.group(1))] = self._value
            self._value = None

    def handle_data(self, data):
        if self._value is not None:
            self._text_parts.append(data)


def _fetch(url: str) -> str:
    logger.info("FIA request: GET %s", url)
    t0 = time.monotonic()
    try:
        result = subprocess.run(["curl", "-sS", "-L", "--fail", url],
                                 capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        logger.warning("FIA response: GET %s -> TIMEOUT after %.2fs",
                        url, time.monotonic() - t0)
        raise
    dt = time.monotonic() - t0
    if result.returncode != 0:
        logger.warning("FIA response: GET %s -> curl exit %d after %.2fs: %s",
                        url, result.returncode, dt, result.stderr.decode(errors="replace").strip())
        raise RuntimeError("curl failed (exit %d) fetching %s: %s"
                            % (result.returncode, url, result.stderr.decode(errors="replace")))
    body = result.stdout.decode("utf-8", errors="replace")
    logger.info("FIA response: GET %s -> OK, %.2fs, %d bytes", url, dt, len(body))
    return body


def _fetch_binary(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    logger.info("FIA request: GET %s (downloading to %s)", url, dest.name)
    t0 = time.monotonic()
    try:
        result = subprocess.run(["curl", "-sS", "-L", "--fail", "-o", str(tmp), url],
                                 capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        logger.warning("FIA response: GET %s -> TIMEOUT after %.2fs",
                        url, time.monotonic() - t0)
        tmp.unlink(missing_ok=True)
        raise
    dt = time.monotonic() - t0
    if result.returncode != 0:
        logger.warning("FIA response: GET %s -> curl exit %d after %.2fs: %s",
                        url, result.returncode, dt, result.stderr.decode(errors="replace").strip())
        tmp.unlink(missing_ok=True)
        raise RuntimeError("curl failed (exit %d) downloading %s: %s"
                            % (result.returncode, url, result.stderr.decode(errors="replace")))
    size = tmp.stat().st_size
    tmp.rename(dest)
    logger.info("FIA response: GET %s -> OK, %.2fs, %d bytes -> %s", url, dt, size, dest)


def _discover_season_path(year: int) -> str | None:
    html = _fetch(BASE_URL + CHAMPIONSHIP_PATH)
    parser = _SeasonOptionParser()
    parser.feed(html)
    return parser.seasons.get(year)


def _parse_published_date(raw: str) -> str:
    return datetime.strptime(raw.strip(), "%d.%m.%y %H:%M").replace(
        tzinfo=timezone.utc).isoformat()


class _EventOptionParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events: list[tuple[str, str]] = []
        self._value = None
        self._text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "option":
            self._value = dict(attrs).get("value")
            self._text_parts = []

    def handle_endtag(self, tag):
        if tag == "option" and self._value is not None:
            text = "".join(self._text_parts).strip()
            if "/event/" in self._value and text:
                self.events.append((text, self._value))
            self._value = None

    def handle_data(self, data):
        if self._value is not None:
            self._text_parts.append(data)


def _name_key(name: str) -> str:
    return truncate_to_grand_prix(name).casefold()


def _fia_event_options(season_path: str) -> list[tuple[str, str]]:
    try:
        parser = _EventOptionParser()
        parser.feed(_fetch(BASE_URL + season_path))
        return parser.events
    except Exception as exc:
        logger.warning("FIA season page event list unavailable: %s", exc)
        return []


def _circuit_map_docs(html: str, window: tuple | None = None) -> list[dict]:
    parser = _DocumentRowParser()
    parser.feed(html)
    docs = []
    for row in parser.docs:
        title = row["title"]
        if not contains_circuit_map(title):
            continue
        published = _parse_published_date(row["date"])
        if window is not None:
            lower, upper = window
            moment = datetime.fromisoformat(published)
            if (lower is not None and moment <= lower) or moment >= upper:
                continue
        docs.append({"title": title, "href": BASE_URL + row["href"], "published_utc": published})
    return docs


def _result(event_url: str, docs: list[dict]) -> dict:
    if not docs:
        return {"found": False, "reason": "no document with 'Circuit Map' in its title",
                "event_url": event_url}
    docs.sort(key=lambda d: d["published_utc"], reverse=True)
    return {"found": True, "event_url": event_url, "candidates": docs, "selected": docs[0]}


def _list_by_date_window(season_path: str, year: int, event_name: str,
                         options: list[tuple[str, str]]) -> dict:
    info = event_window(year, event_name)
    if info is None:
        return {"found": False,
                "reason": "event %r not found in the %d calendar" % (event_name, year)}
    known = {_name_key(n) for n in info["names"]}
    window = (info["previous_end_utc"], info["first_start_utc"])
    docs: list[dict] = []
    pages: list[str] = []
    for text, value in options:
        if _name_key(text) in known:
            continue
        url = BASE_URL + value
        try:
            html = _fetch(url)
        except Exception as exc:
            logger.warning("FIA candidate event page skipped (%s): %s", text, exc)
            continue
        pages.append(url)
        docs.extend(_circuit_map_docs(html, window))
    if not pages:
        return {"found": False,
                "reason": "no FIA event page unmatched by the calendar could be read"}
    result = _result(pages[0], docs)
    if not docs:
        result["reason"] = ("no Circuit Map document published between the previous event's "
                            "end and the first session on unmatched FIA event pages")
    return result


def list_circuit_map_documents(season_path: str, event_name: str,
                               year: int | None = None) -> dict:
    """List circuit map documents."""
    options = _fia_event_options(season_path) if year is not None else []
    if year is not None and options:
        wanted = _name_key(event_name)
        for text, value in options:
            if _name_key(text) == wanted:
                event_url = BASE_URL + value
                return _result(event_url, _circuit_map_docs(_fetch(event_url)))
        return _list_by_date_window(season_path, year, event_name, options)

    event_url = BASE_URL + season_path + "/event/" + quote(truncate_to_grand_prix(event_name))
    return _result(event_url, _circuit_map_docs(_fetch(event_url)))


def find_circuit_map_documents(year: int, event_name: str) -> dict:
    season_path = _discover_season_path(year)
    if season_path is None:
        return {"found": False,
                "reason": "no SEASON %d option found on the FIA documents page" % year}
    return list_circuit_map_documents(season_path, event_name, year)


def _catalog_path(year: int) -> Path:
    return event_key_service.season_path(CACHE_DIR, year) / _CATALOG_FILE


def _load_catalog(year: int) -> dict:
    try:
        with open(_catalog_path(year)) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"events": {}}


def _save_catalog(year: int, catalog: dict) -> None:
    path = _catalog_path(year)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(catalog, f, indent=2, sort_keys=True)
    tmp.replace(path)


def catalog_entry(year: int, event_name: str) -> dict | None:
    return _load_catalog(year)["events"].get(event_name)


_ATTEMPT_FIELDS = ("track_map_attempt_started_utc", "track_map_attempt_finished_utc",
                   "track_map_built_utc", "attempts")
_FAILED_OUTCOMES = ("timeout", "build_failed", "exception")


def record_document(year: int, event_name: str, record: dict, track_map_ok: bool,
                    failure: str | None = None, failure_kind: str | None = None) -> dict:
    with _catalog_lock:
        catalog = _load_catalog(year)
        prior = catalog["events"].get(event_name)
        seen_utc = record["seen_utc"]
        if prior is not None and prior.get("url") == record["url"] and prior.get("seen_utc"):
            seen_utc = prior["seen_utc"]
        entry = {
            "event_name": event_name,
            "url": record["url"],
            "seen_utc": seen_utc,
            "downloaded_utc": record["downloaded_utc"],
            "track_map": "success" if track_map_ok else "failed",
        }
        if prior is not None:
            entry.update({k: prior[k] for k in _ATTEMPT_FIELDS if k in prior})
        if not track_map_ok:
            entry["failure"] = failure or "track map generation failed"
            kind = failure_kind or (prior or {}).get("failure_kind")
            if kind:
                entry["failure_kind"] = kind
        catalog["events"][event_name] = entry
        _save_catalog(year, catalog)
        return entry


def record_track_map_attempt(year: int, event_name: str, *, started_utc: str, finished_utc: str,
                             outcome: str, failure: str | None = None,
                             new_attempt: bool = True) -> dict | None:
    with _catalog_lock:
        catalog = _load_catalog(year)
        entry = catalog["events"].get(event_name)
        if entry is None:
            if outcome not in _FAILED_OUTCOMES:
                return None
            entry = {"event_name": event_name, "url": None, "seen_utc": None,
                     "downloaded_utc": None}
        entry["track_map_attempt_started_utc"] = started_utc
        entry["track_map_attempt_finished_utc"] = finished_utc
        entry.setdefault("track_map_built_utc", None)
        entry["attempts"] = int(entry.get("attempts") or 0) + (1 if new_attempt else 0)
        if outcome == "built":
            entry["track_map"] = "success"
            entry["track_map_built_utc"] = finished_utc
            entry.pop("failure", None)
            entry.pop("failure_kind", None)
        elif outcome in _FAILED_OUTCOMES:
            entry["track_map"] = "failed"
            entry["failure_kind"] = outcome
            entry["failure"] = failure or entry.get("failure") or "track map generation failed"
        catalog["events"][event_name] = entry
        _save_catalog(year, catalog)
        return entry


def _safe_dirname(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]", "", name).strip().replace(" ", "_")


def _matches_event_name(a: str, b: str) -> bool:
    return truncate_to_grand_prix(a).casefold() == truncate_to_grand_prix(b).casefold()


def _local_pdf_path(year: int, event_name: str, url: str) -> Path:
    return TMP_DIR / f"fia_doc_{_safe_dirname(f'{year}_{event_name}')}_{Path(url).name}"


def _validate_document(dest: Path):
    return validate_track_map_pdf(dest)


def _validate_reporting(dest: Path, year: int, event_name: str, url: str):
    try:
        return _validate_document(dest)
    except Exception as exc:
        parse_alerts.report("validate", exc, event=f"{year} {event_name}", document=url,
                            exc_info=True, log=logger)
        raise


def _reusable_download(year: int, event_name: str, candidate: dict) -> dict | None:
    entry = catalog_entry(year, event_name)
    if not entry or entry.get("url") != candidate["href"] or not entry.get("downloaded_utc"):
        return None
    dest = _local_pdf_path(year, event_name, candidate["href"])
    if not dest.is_file():
        return None
    validation = _validate_reporting(dest, year, event_name, candidate["href"])
    if not validation.ok:
        return None
    logger.info("FIA documents: reusing downloaded %s %s -> %s", year, event_name, dest)
    return {
        "url": candidate["href"],
        "title": candidate["title"],
        "seen_utc": entry["seen_utc"],
        "downloaded_utc": entry["downloaded_utc"],
        "local_path": str(dest),
        "track_map_page": validation.page,
    }


def fetch_event_document(year: int, event_name: str) -> dict | None:
    """Fetch event document."""
    result = find_circuit_map_documents(year, event_name)
    if not result["found"]:
        logger.info("FIA documents: no Circuit Map found yet for %s %s", year, event_name)
        return None

    rejections = []
    first_rejected = None
    for candidate in result["candidates"]:
        reused = _reusable_download(year, event_name, candidate)
        if reused is not None:
            return reused
        seen_utc = datetime.now(timezone.utc).isoformat()
        dest = _local_pdf_path(year, event_name, candidate["href"])
        try:
            _fetch_binary(candidate["href"], dest)
        except Exception as exc:
            parse_alerts.report("download", exc, event=f"{year} {event_name}",
                                document=candidate["href"], log=logger)
            raise
        downloaded_utc = datetime.now(timezone.utc).isoformat()

        validation = _validate_reporting(dest, year, event_name, candidate["href"])
        if not validation.ok:
            rejections.append((candidate["title"], validation.reason, validation.detail))
            if first_rejected is None:
                first_rejected = {
                    "url": candidate["href"], "seen_utc": seen_utc, "downloaded_utc": downloaded_utc}
            parse_alerts.report("validate", f"{validation.reason}: {validation.detail}",
                                event=f"{year} {event_name}", document=candidate["href"], log=logger)
            dest.unlink(missing_ok=True)
            continue

        logger.info("FIA documents: downloaded and validated %s %s -> %s (page %d)",
                    year, event_name, dest, validation.page)
        return {
            "url": candidate["href"],
            "title": candidate["title"],
            "seen_utc": seen_utc,
            "downloaded_utc": downloaded_utc,
            "local_path": str(dest),
            "track_map_page": validation.page,
        }

    if rejections:
        logger.info(
            "FIA documents: track map probably not yet available for %s %s -- "
            "tried %d candidate(s), all rejected: %s",
            year, event_name, len(rejections), rejections,
        )
        _record_rejection(year, event_name, first_rejected, rejections)
    return None


def _record_rejection(year: int, event_name: str, record: dict, rejections: list) -> None:
    prior = catalog_entry(year, event_name)
    if prior is not None and prior.get("track_map") == "success":
        return
    failure = "; ".join(f"{title}: {reason} ({detail})" for title, reason, detail in rejections)
    record_document(year, event_name, record, False, f"rejected at validation: {failure}",
                    failure_kind="rejected")


def _parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _event_window(event: dict) -> tuple[datetime, datetime, datetime]:
    starts = [_parse_iso(s["start_utc"]) for s in event["sessions"]]
    ends = [_parse_iso(s["end_utc"]) for s in event["sessions"] if s.get("end_utc")]
    first_start = min(starts)
    last_end = max(ends) if ends else max(starts)
    settle_end = (last_end.replace(hour=0, minute=0, second=0, microsecond=0)
                  + timedelta(days=2))
    return first_start, last_end, settle_end


def _next_future_event(year: int, now: datetime | None = None) -> dict | None:
    """Next future event."""
    now = now or datetime.now(timezone.utc)
    store = _load_calendar_store(year)
    events = [e for e in store["events"] if e["year"] == year and e["status"] == "active"]
    future = [(e, _event_window(e)[0]) for e in events if _event_window(e)[0] > now]
    return min(future, key=lambda x: x[1])[0] if future else None


def _next_session(year: int, now: datetime | None = None) -> tuple[dict, datetime] | None:
    """Next session."""
    now = now or datetime.now(timezone.utc)
    for y in (year, year + 1):
        store = _load_calendar_store(y)
        best = None
        for event in store["events"]:
            if event["year"] != y or event["status"] != "active":
                continue
            for session in event["sessions"]:
                start = _parse_iso(session["start_utc"])
                if start > now and (best is None or start < best[1]):
                    best = (event, start)
        if best is not None:
            return best
    return None

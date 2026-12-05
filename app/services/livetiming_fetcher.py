"""Livetiming fetcher."""

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import aiohttp

from app import settings
from app.config import REPLAY_DEBUG, CACHE_DIR
from app.notifications import send_notification
from app.processing.database import transient_db_path
from app.processing.file_reader import load_session_info_from_live_jsonl, parse_scheduled_start_utc
from app.processing.preprocessor import SessionPreProcessor
from app.services import event_key_service
from app.services import calendar_service
from app.services import circuit_geo
from app.services.track_map_validator import truncate_to_grand_prix

logger = logging.getLogger(__name__)


LIVE_MARKER_FILENAME = ".live"


def is_jsonl_complete(live_file: Path) -> bool:
    try:
        size = live_file.stat().st_size
    except OSError:
        return False
    if size == 0:
        return False
    tail_bytes = int(settings.get("livetimingFetch.completenessTailBytes", 65536))
    try:
        with live_file.open("rb") as fh:
            fh.seek(max(0, size - tail_bytes))
            tail = fh.read().decode("utf-8", "ignore")
    except OSError:
        return False
    if '"Status": "Ends"' not in tail:
        return False
    return _has_timing_data(live_file)


def _has_timing_data(live_file: Path) -> bool:
    needle = b'"Type": "TimingData"'
    overlap = len(needle) - 1
    try:
        with live_file.open("rb") as fh:
            carry = b""
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    return False
                if needle in carry + chunk:
                    return True
                carry = chunk[-overlap:]
    except OSError:
        return False


def _livetiming_base_url() -> str:
    base = settings.get("endpoints.f1LivetimingBase", "https://livetiming.formula1.com")
    static_path = settings.get("endpoints.f1LivetimingStaticPath", "/static")
    return f"{base}{static_path}"

def _cdn_headers(url: str) -> dict:
    from urllib.parse import urlparse
    from app.services.auth_service import auth_service
    token = auth_service._load_token()
    if not token:
        return {}
    if urlparse(url).netloc != urlparse(_livetiming_base_url()).netloc:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _cdn_get(session, url: str):
    headers = _cdn_headers(url)
    return session.get(url, headers=headers) if headers else session.get(url)


def _topic_catalog() -> dict:
    """Topic catalog."""
    from app.processing.preprocessor import TOPICS_CATALOG_FILE, ensure_topics_catalog_initialized
    ensure_topics_catalog_initialized()
    try:
        data = json.loads(TOPICS_CATALOG_FILE.read_text())
    except (FileNotFoundError, ValueError, OSError):
        logger.error("f1_signalr_topics.json unreadable even after initialization")
        return {}
    return data if isinstance(data, dict) else {}


def _topics_by_category(category: str) -> list[str]:
    catalog = _topic_catalog()
    topics = sorted(
        t for t, v in catalog.items()
        if isinstance(v, dict) and v.get("category") == category
    )
    if not topics:
        logger.warning(
            f"No topics with category '{category}' found in f1_signalr_topics.json"
        )
    return topics


def get_common_topics() -> list[str]:
    return _topics_by_category("common")


def get_race_only_topics() -> list[str]:
    return _topics_by_category("raceOnly")


def get_topics_for_session(is_race: bool) -> list[str]:
    common = get_common_topics()
    if not is_race:
        return common
    race_only = get_race_only_topics()
    return common + [t for t in race_only if t not in common]


@dataclass
class Meeting:
    key: int
    name: str
    official_name: str
    location: str
    country: str
    circuit: str
    number: int = 0
    sessions: list["Session"] = field(default_factory=list)


@dataclass
class Session:
    key: int
    name: str
    type: str
    path: Optional[str]
    start_date: Optional[datetime]
    end_date: Optional[datetime]
    gmt_offset: Optional[str]


class LiveTimingFetcher:
    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._session: Optional[aiohttp.ClientSession] = None
        self._session_path_cache: dict[str, Path] = {}
        self._live_session_info_cache: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout_s = settings.get("livetimingFetch.requestTimeoutSeconds", 60)
            user_agent = settings.get("livetimingFetch.userAgent", "F1-Timing-App/1.0")
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=timeout_s),
                headers={"User-Agent": user_agent},
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def get_meetings(self, year: int) -> list[Meeting]:
        url = f"{_livetiming_base_url()}/{year}/Index.json"
        logger.info(f"Fetching meetings index: {url}")

        session = await self._get_session()
        try:
            async with _cdn_get(session, url) as response:
                response.raise_for_status()
                text = await response.text()
                if text.startswith('\ufeff'):
                    text = text[1:]
                data = json.loads(text)
        except aiohttp.ClientError as e:
            logger.error(f"Failed to fetch meetings: {e}")
            if getattr(e, "status", None) == 401:
                logger.error("F1 requires a login for the livetiming CDN: no f1auth token, or it has expired. "
                             "Log in again (python -m app.cli.login).")
            raise

        meetings = []
        round_number = 0
        raw_meetings = data.get("Meetings", [])
        logger.info(f"API returned {len(raw_meetings)} meetings for {year}")

        for m in raw_meetings:
            try:
                sessions = []
                for s in m.get("Sessions", []):
                    start_date = None
                    end_date = None
                    if s.get("StartDate"):
                        try:
                            start_date = datetime.fromisoformat(s["StartDate"].replace("Z", "+00:00"))
                        except ValueError:
                            try:
                                start_date = datetime.fromisoformat(s["StartDate"])
                            except ValueError:
                                logger.warning(f"Could not parse StartDate: {s.get('StartDate')}")
                    if s.get("EndDate"):
                        try:
                            end_date = datetime.fromisoformat(s["EndDate"].replace("Z", "+00:00"))
                        except ValueError:
                            try:
                                end_date = datetime.fromisoformat(s["EndDate"])
                            except ValueError:
                                logger.warning(f"Could not parse EndDate: {s.get('EndDate')}")

                    sessions.append(Session(
                        key=s.get("Key", 0),
                        name=s.get("Name", ""),
                        type=s.get("Type", ""),
                        path=s.get("Path"),
                        start_date=start_date,
                        end_date=end_date,
                        gmt_offset=s.get("GmtOffset"),
                    ))

                country = m.get("Country", {})
                circuit = m.get("Circuit", {})
                meeting_name = m.get("Name", "")

                is_testing = "test" in meeting_name.lower()
                if not is_testing:
                    round_number += 1
                event_number = 0 if is_testing else round_number

                meetings.append(Meeting(
                    key=m.get("Key", 0),
                    name=meeting_name,
                    official_name=m.get("OfficialName", ""),
                    location=m.get("Location", ""),
                    country=country.get("Name", "") if isinstance(country, dict) else str(country),
                    circuit=circuit.get("ShortName", "") if isinstance(circuit, dict) else str(circuit),
                    number=event_number,
                    sessions=sessions,
                ))
            except Exception as e:
                logger.error(f"Failed to parse meeting: {m.get('Name', 'unknown')} - {e}")

        logger.info(f"Found {len(meetings)} meetings for {year}")

        return meetings

    async def get_session_by_name(
        self, year: int, meeting_name: str, session_type: str,
        meeting_key: int | None = None,
    ) -> Optional[tuple[Meeting, Session]]:
        meetings = await self.get_meetings(year)

        session_type_map = {
            "FP1": "Practice 1",
            "FP2": "Practice 2",
            "FP3": "Practice 3",
            "Q": "Qualifying",
            "SQ": "Sprint Qualifying",
            "S": "Sprint",
            "R": "Race",
            "Practice 1": "Practice 1",
            "Practice 2": "Practice 2",
            "Practice 3": "Practice 3",
            "Qualifying": "Qualifying",
            "Sprint Qualifying": "Sprint Qualifying",
            "Sprint": "Sprint",
            "Race": "Race",
            "Grand Prix": "Race",
        }
        target_session = session_type_map.get(session_type, session_type)

        for meeting in meetings:
            if meeting_key is not None:
                if meeting.key != meeting_key:
                    continue
            else:
                name_matches = (truncate_to_grand_prix(meeting_name).casefold()
                                 == meeting.name.casefold())
                if not name_matches and not circuit_geo.locations_match(
                        meeting_name, meeting.location):
                    calendar_location = calendar_service.location_for_event(year, meeting_name)
                    if not calendar_location or not circuit_geo.locations_match(
                            calendar_location, meeting.location):
                        continue

            for session in meeting.sessions:
                if session.name == target_session:
                    return meeting, session
            for session in meeting.sessions:
                if session.type == session_type and session.name not in ["Sprint"]:
                    return meeting, session

        return None

    @staticmethod
    def _gmt_offset(text) -> timedelta:
        match = re.fullmatch(r"\s*([+-])?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*", text or "")
        if match is None:
            return timedelta(0)
        delta = timedelta(hours=int(match.group(2)), minutes=int(match.group(3)),
                          seconds=int(match.group(4) or 0))
        return -delta if match.group(1) == "-" else delta

    @classmethod
    def _session_start_utc(cls, session: Session) -> Optional[datetime]:
        start = session.start_date
        if start is None:
            return None
        if start.tzinfo is None:
            return (start - cls._gmt_offset(session.gmt_offset)).replace(tzinfo=timezone.utc)
        return start.astimezone(timezone.utc)

    @classmethod
    def _meeting_key_date(cls, meeting: Meeting, session: Session) -> Optional[str]:
        sessions = list(meeting.sessions)
        if session not in sessions:
            sessions.append(session)
        timed = [(cls._session_start_utc(s), s) for s in sessions]
        timed = [(start, s) for start, s in timed if start is not None]
        races = [start for start, s in timed if s.type == "Race" and s.name != "Sprint"]
        if races:
            return max(races).date().isoformat()
        if timed:
            return max(start for start, _ in timed).date().isoformat()
        for s in sessions:
            found = re.search(r"\d{4}-\d{2}-\d{2}", s.path or "")
            if found:
                return found.group(0)
        return None

    def _get_session_cache_dir(self, year: int, meeting: Meeting, session: Session,
                               ensure: bool = False) -> Path:
        """Get session cache dir."""
        resolve = event_key_service.ensure_event_folder if ensure else event_key_service.locate
        found = resolve(year, name=meeting.name or None, location=meeting.location,
                        date=self._meeting_key_date(meeting, session), cache_root=self.cache_dir)
        if found is None:
            raise ValueError(
                f"No cache folder can be resolved for {year} {meeting.location}: "
                f"not in the calendar and no session date is known")
        return event_key_service.session_path(self.cache_dir, year, found["cache_key"], session.name)

    @staticmethod
    def _dir_downloaded(session_dir: Path) -> bool:
        live = session_dir / "live.jsonl"
        return live.exists() and live.stat().st_size > 0

    def is_session_cached(self, year: int, meeting: Meeting, session: Session) -> bool:
        return self._dir_downloaded(self._get_session_cache_dir(year, meeting, session))

    def get_cached_sessions(self) -> list[dict[str, Any]]:
        sessions = []

        for year_dir in event_key_service.season_dirs(self.cache_dir):
            if year_dir.name.isdigit() and len(year_dir.name) == 4:
                year = year_dir.name
                for event_dir in year_dir.iterdir():
                    if not event_dir.is_dir():
                        continue

                    parsed_key = event_key_service.parse_cache_key(event_dir.name)
                    if parsed_key is not None:
                        location = parsed_key["location"]
                    else:
                        event_parts = event_dir.name.split("_", 1)
                        location = event_parts[1] if len(event_parts) > 1 else event_dir.name

                    for session_dir in event_dir.iterdir():
                        if not session_dir.is_dir():
                            continue

                        live_file = session_dir / "live.jsonl"
                        if not self._dir_downloaded(session_dir):
                            continue

                        session_name = session_dir.name
                        cache_key = event_key_service.session_id_prefix(year, event_dir.name) + session_dir.name

                        info = self._build_session_info(
                            session_dir, live_file, cache_key,
                            year, location, session_name
                        )
                        info["event"] = event_dir.name
                        sessions.append(info)
            else:
                live_file = year_dir / "live.jsonl"
                if self._dir_downloaded(year_dir):
                    info = self._build_session_info_legacy(year_dir, live_file)
                    sessions.append(info)

        self._prune_live_session_info_cache()
        return sorted(sessions, key=lambda x: x.get("modified", ""), reverse=True)

    def _build_session_info(
        self, session_dir: Path, live_file: Path, cache_key: str,
        year: str, location: str, session_name: str
    ) -> dict[str, Any]:
        info = {
            "name": cache_key,
            "path": str(session_dir),
            "year": year,
            "meeting": "",
            "location": location,
            "session": session_name,
            "session_type": "",
        }

        session_info = self._live_session_info(live_file)
        meeting_info = session_info.get("Meeting", {})
        info["meeting"] = meeting_info.get("Name", "")
        info["session_type"] = session_info.get("Type", "")

        stat = live_file.stat()
        info["size_mb"] = round(stat.st_size / (1024 * 1024), 2)
        info["modified"] = datetime.fromtimestamp(stat.st_mtime).isoformat()

        info["has_jsonl"] = live_file.exists() and is_jsonl_complete(live_file)
        info["has_audio"] = any(
            (session_dir / f).exists() and (session_dir / f).stat().st_size > 0
            for f in ("commentary.aac", "commentary.001.aac")
        )

        info["data_status"] = (
            "present" if (live_file.exists() and live_file.stat().st_size > 0)
            else "absent"
        )
        info["audio_status"] = "present" if info["has_audio"] else "absent"
        try:
            from app.services import weather_radar
            has_wx = weather_radar.has_cached_weather(session_dir)
        except Exception:
            has_wx = False
        info["weather_status"] = "present" if has_wx else "absent"

        return info

    def _live_session_info(self, live_file: Path) -> dict[str, Any]:
        memo = getattr(self, "_live_session_info_cache", None)
        if memo is None:
            memo = self._live_session_info_cache = {}
        try:
            st = live_file.stat()
        except OSError:
            memo.pop(live_file, None)
            return {}
        signature = (st.st_mtime_ns, st.st_size)
        cached = memo.get(live_file)
        if cached is not None and cached[0] == signature:
            return cached[1]
        session_info = load_session_info_from_live_jsonl(live_file.parent)
        if session_info:
            memo[live_file] = (signature, session_info)
        else:
            memo.pop(live_file, None)
        return session_info

    def _prune_live_session_info_cache(self) -> None:
        memo = getattr(self, "_live_session_info_cache", None)
        if not memo:
            return
        for live_file in list(memo):
            if not live_file.exists():
                memo.pop(live_file, None)

    def _build_session_info_legacy(self, session_dir: Path, live_file: Path) -> dict[str, Any]:
        info = {"name": session_dir.name, "path": str(session_dir)}

        session_info = self._live_session_info(live_file)
        if session_info:
            meeting_info = session_info.get("Meeting", {})
            info["year"] = session_dir.name.split("_")[0]
            info["meeting"] = meeting_info.get("Name", "")
            info["location"] = meeting_info.get("Location", "")
            info["session"] = session_info.get("Name", "")
            info["session_type"] = session_info.get("Type", "")

        stat = live_file.stat()
        info["size_mb"] = round(stat.st_size / (1024 * 1024), 2)
        info["modified"] = datetime.fromtimestamp(stat.st_mtime).isoformat()

        return info

    def find_cached_session_path(self, cache_key: str) -> Optional[Path]:
        session_path_cache = getattr(self, "_session_path_cache", None)
        if session_path_cache is None:
            session_path_cache = self._session_path_cache = {}

        cached = session_path_cache.get(cache_key)
        if cached is not None:
            if cached.exists():
                return cached
            del session_path_cache[cache_key]

        for session in self.get_cached_sessions():
            if session["name"] == cache_key:
                path = Path(session["path"])
                session_path_cache[cache_key] = path
                return path

        legacy_path = event_key_service.legacy_session_path(self.cache_dir, cache_key)
        if legacy_path is not None and event_key_service.holds_capture(legacy_path):
            session_path_cache[cache_key] = legacy_path
            return legacy_path

        return None

    async def fetch_session(
        self,
        year: int,
        meeting: Meeting,
        session: Session,
        force: bool = False,
        progress_callback: Optional[callable] = None,
    ) -> Path:
        if not session.path:
            raise ValueError(f"Session {session.name} has no path - may not be completed yet")

        cache_dir = self._get_session_cache_dir(year, meeting, session, ensure=True)
        live_file = cache_dir / "live.jsonl"

        if not force and is_jsonl_complete(live_file):
            logger.info(f"Session already cached: {cache_dir}")
            return cache_dir

        logger.info(f"Fetching session: {year} {meeting.location} {session.name}")
        cache_dir.mkdir(parents=True, exist_ok=True)

        prefix = f"{_livetiming_base_url()}/{session.path}"

        if progress_callback:
            progress_callback("SessionInfo", "fetching")

        session_info_json = await self._fetch_json_file(prefix, "SessionInfo")
        ec_data = await self._fetch_topic_data(prefix, "ExtrapolatedClock")

        session_start = None

        if ec_data:
            first_ec = ec_data[0]
            ec_utc = first_ec["data"].get("Utc")
            if ec_utc:
                try:
                    utc_time = datetime.fromisoformat(ec_utc.replace("Z", "+00:00"))
                except ValueError:
                    utc_time = datetime.fromisoformat(ec_utc)
                session_start = utc_time - first_ec["offset"]
                logger.info(f"Session start from ExtrapolatedClock: {session_start} "
                            f"(Utc={ec_utc}, offset={first_ec['offset']})")

        if not session_start:
            heartbeat_data = await self._fetch_topic_data(prefix, "Heartbeat")
            if heartbeat_data:
                first_hb = heartbeat_data[0]
                hb_utc = first_hb["data"].get("Utc")
                if hb_utc:
                    try:
                        utc_time = datetime.fromisoformat(hb_utc.replace("Z", "+00:00"))
                    except ValueError:
                        utc_time = datetime.fromisoformat(hb_utc)
                    session_start = utc_time - first_hb["offset"]
                    logger.warning(f"Session start from Heartbeat (fallback): {session_start}")

        if not session_start:
            if session.start_date:
                session_start = session.start_date
                logger.warning(f"Using scheduled session start time: {session_start}")
            else:
                session_start = datetime.now(timezone.utc).replace(tzinfo=None)
                logger.warning("Could not determine session start time, using current time")

        canonical_topics = get_topics_for_session(session.type == "Race")
        index_json = await self._fetch_json_file(prefix, "Index")

        if index_json and "Feeds" in index_json:
            available_feeds = set(index_json["Feeds"])
            topics = [t for t in canonical_topics if t in available_feeds]
            skipped = [t for t in canonical_topics if t not in available_feeds]
            if skipped:
                logger.info(
                    f"Index.json for {session.name} lists {len(available_feeds)} feed(s); "
                    f"skipping {len(skipped)} canonical topic(s) not available for this "
                    f"session: {skipped}"
                )

            new_feeds = sorted(available_feeds - set(canonical_topics))
            if new_feeds:
                await self._report_new_topics(session, new_feeds)
                topics.extend(new_feeds)
        else:
            topics = list(canonical_topics)
            logger.info(
                f"Index.json unavailable for {session.name} (not yet archived, or "
                f"fetch/parse failed); falling back to the full canonical topic list "
                f"({len(topics)} topics) ungated"
            )

        all_messages = []

        retries = int(settings.get("livetimingFetch.topicRetries", 3))
        base_delay = settings.get("livetimingFetch.topicRetryBaseSeconds", 1)

        async def fetch_topic(topic: str):
            if progress_callback:
                progress_callback(topic, "fetching")
            attempt = 0
            while True:
                try:
                    messages = await self._fetch_topic_data(prefix, topic, session_start)
                except Exception as e:
                    status = getattr(e, "status", None)
                    permanent = (
                        isinstance(e, aiohttp.ClientResponseError)
                        and 400 <= status < 500 and status != 429
                    )
                    if status == 404:
                        messages = []
                    elif permanent or attempt >= retries or not isinstance(
                            e, (aiohttp.ClientError, TimeoutError)):
                        logger.error(f"Failed to fetch {topic}: {e}")
                        if progress_callback:
                            progress_callback(topic, f"failed: {e}")
                        raise
                    else:
                        delay = base_delay * (2 ** attempt)
                        attempt += 1
                        logger.warning(
                            f"Retrying {topic} in {delay}s "
                            f"(retry {attempt} of {retries}): {e}")
                        await asyncio.sleep(delay)
                        continue
                if progress_callback:
                    progress_callback(topic, f"done ({len(messages)} messages)")
                return messages

        concurrency = int(settings.get("livetimingFetch.downloadConcurrency", 5))
        semaphore = asyncio.Semaphore(concurrency)

        async def fetch_with_semaphore(topic):
            async with semaphore:
                return await fetch_topic(topic)

        results = await asyncio.gather(*[fetch_with_semaphore(t) for t in topics])

        for messages in results:
            all_messages.extend(messages)

        def _sort_and_write():
            all_messages.sort(key=lambda m: m["timestamp"])
            logger.info(f"Fetched {len(all_messages)} total messages")

            tmp_file = live_file.with_name(live_file.name + ".tmp")
            try:
                with open(tmp_file, "w", encoding="utf-8") as f:
                    for msg in all_messages:
                        line = {
                            "Type": msg["topic"],
                            "Json": msg["data"],
                            "DateTime": msg["timestamp"].isoformat(),
                        }
                        f.write(json.dumps(line) + "\n")
                tmp_file.replace(live_file)
            finally:
                tmp_file.unlink(missing_ok=True)

            (cache_dir / LIVE_MARKER_FILENAME).unlink(missing_ok=True)

        await asyncio.to_thread(_sort_and_write)

        logger.info(f"Session data saved to {cache_dir}")

        if progress_callback:
            progress_callback("Processing", "building session database")
        scheduled_start_utc = parse_scheduled_start_utc(session_info_json or {})
        pre = SessionPreProcessor(cache_dir, "", scheduled_start_utc=scheduled_start_utc)
        try:
            await pre.run(force=True)
        finally:
            pre.close()
        if not REPLAY_DEBUG:
            db_path = transient_db_path(cache_dir)
            for suffix in ("", "-wal", "-shm"):
                db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
        logger.info(f"Session processed for {cache_dir}")

        return cache_dir

    async def _fetch_topic_data(
        self,
        url_prefix: str,
        topic: str,
        session_start: Optional[datetime] = None,
    ) -> list[dict[str, Any]]:
        url = f"{url_prefix}{topic}.jsonStream"
        logger.debug(f"Fetching {topic} from {url}")

        session = await self._get_session()
        try:
            async with _cdn_get(session, url) as response:
                if response.status == 404:
                    logger.debug(f"Topic {topic} not found (404)")
                    return []
                if response.status == 403:
                    logger.warning(
                        f"{topic}: 403 from the livetiming CDN — it blocks VPN/datacenter "
                        "IPs (CloudFront WAF); retry from a residential connection.")
                response.raise_for_status()
                raw_data = await response.text()
        except aiohttp.ClientError as e:
            logger.warning(f"Failed to fetch {topic}: {e}")
            raise

        if raw_data.startswith('\ufeff'):
            raw_data = raw_data[1:]

        messages = []
        for line in raw_data.strip().split("\n"):
            if not line.strip():
                continue

            try:
                offset_str = line[:12]
                json_str = line[12:]

                parts = offset_str.split(":")
                hours = int(parts[0])
                minutes = int(parts[1])
                seconds_parts = parts[2].split(".")
                seconds = int(seconds_parts[0])
                milliseconds = int(seconds_parts[1]) if len(seconds_parts) > 1 else 0

                offset = timedelta(
                    hours=hours,
                    minutes=minutes,
                    seconds=seconds,
                    milliseconds=milliseconds,
                )

                if session_start:
                    timestamp = session_start + offset
                else:
                    timestamp = datetime.now(timezone.utc).replace(tzinfo=None)

                data = json.loads(json_str)

                messages.append({
                    "topic": topic,
                    "timestamp": timestamp,
                    "offset": offset,
                    "data": data,
                })

            except (ValueError, json.JSONDecodeError) as e:
                logger.warning(f"Failed to parse line in {topic}: {e}")
                continue

        logger.debug(f"Parsed {len(messages)} messages from {topic}")
        return messages

    async def _fetch_json_file(
        self,
        url_prefix: str,
        name: str,
    ) -> Optional[dict[str, Any]]:
        url = f"{url_prefix}{name}.json"
        logger.debug(f"Fetching JSON file {name} from {url}")

        session = await self._get_session()
        try:
            async with _cdn_get(session, url) as response:
                if response.status == 404:
                    logger.debug(f"JSON file {name} not found (404)")
                    return None
                response.raise_for_status()
                text = await response.text()
                if text.startswith('\ufeff'):
                    text = text[1:]
                return json.loads(text)
        except aiohttp.ClientError as e:
            logger.warning(f"Failed to fetch JSON file {name}: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse JSON file {name}: {e}")
            return None

    async def _report_new_topics(self, session: "Session", new_feeds: list[str]) -> None:
        logger.warning(
            f"Index.json for {session.name} lists {len(new_feeds)} feed(s) not present "
            f"in either canonical topic list (common / raceOnly): "
            f"{new_feeds}. Downloading them anyway; consider adding a category to "
            f"f1_signalr_topics_seed.json."
        )
        if not settings.get("ntfy.newTopicDetected", True):
            return
        try:
            await asyncio.to_thread(
                send_notification,
                "F1Unleashed: new SignalR topic detected",
                f"{session.name}'s Index.json lists topic(s) not in the known "
                f"catalog: {', '.join(new_feeds)}",
                priority="default",
                tags="satellite,formula1",
            )
        except Exception as e:
            logger.warning(f"Failed to send new-topic notification: {e}")

    async def fetch_session_by_name(
        self,
        year: int,
        meeting_name: str,
        session_type: str,
        force: bool = False,
        progress_callback: Optional[callable] = None,
        meeting_key: int | None = None,
    ) -> Optional[Path]:
        result = await self.get_session_by_name(year, meeting_name, session_type, meeting_key)
        if not result:
            logger.error(f"Session not found: {year} {meeting_name} {session_type}")
            return None

        meeting, session = result
        return await self.fetch_session(year, meeting, session, force, progress_callback)


livetiming_fetcher = LiveTimingFetcher()

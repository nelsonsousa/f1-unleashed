"""Session info processor."""

import unicodedata
from datetime import datetime, timedelta
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor


def _parse_utc(utc_str: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None


def _normalize_circuit(name: str) -> str:
    """Normalize circuit."""
    if not name:
        return ""
    nfkd = unicodedata.normalize("NFD", name)
    ascii_name = "".join(c for c in nfkd if not unicodedata.combining(c))
    return ascii_name.strip().replace(" ", "_")


class SessionInfoProcessor(Processor):

    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._expected_key: Optional[int] = None
        self._session_type: str = ""
        self._session_name: str = ""
        self._session_number: int = 0
        self._session_status: str = ""
        self._gmt_offset: str = ""
        self._start_date: str = ""
        self._meeting_name: str = ""
        self._circuit: str = ""
        self._qualifying_part: int = 0
        self._first_valid_time: Optional[datetime] = None
        self._last_meeting_name: Optional[str] = None
        self._last_badge: Optional[str] = None
        self._last_circuit: Optional[str] = None
        self._last_session_info: Optional[dict] = None

    def subscribe(self) -> None:
        self._bus.on("SessionInfo", self._handle)
        self._bus.on("SessionData", self._handle_session_data)

    def _handle(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return

        session_key = data.get("Key")
        if session_key is not None:
            if self._expected_key is None:
                self._expected_key = session_key
            elif session_key != self._expected_key:
                return

        if "Type" in data:
            self._session_type = data["Type"]
        if "Name" in data:
            self._session_name = data["Name"]
        if "Number" in data and data["Number"] is not None:
            try:
                self._session_number = int(data["Number"])
            except (TypeError, ValueError):
                pass
        if "SessionStatus" in data:
            self._session_status = data["SessionStatus"]
        if "GmtOffset" in data:
            self._gmt_offset = data["GmtOffset"]
        if "StartDate" in data:
            self._start_date = data["StartDate"]
        meeting = data.get("Meeting")
        if isinstance(meeting, dict):
            if "Name" in meeting:
                self._meeting_name = meeting["Name"]
            circuit = meeting.get("Circuit")
            if isinstance(circuit, dict) and circuit.get("ShortName"):
                self._circuit = circuit["ShortName"]

        self._emit(clock_time)

    def _handle_session_data(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        changed = False

        status_series = data.get("StatusSeries")
        if isinstance(status_series, (dict, list)):
            items = status_series.values() if isinstance(status_series, dict) else status_series
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                if not self._is_valid_time(_parse_utc(entry.get("Utc", ""))):
                    continue
                ss = entry.get("SessionStatus")
                if ss and ss != self._session_status:
                    self._session_status = ss
                    changed = True

        series = data.get("Series")
        if isinstance(series, (dict, list)):
            items = series.values() if isinstance(series, dict) else series
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                if not self._is_valid_time(_parse_utc(entry.get("Utc", ""))):
                    continue
                qp_raw = entry.get("QualifyingPart")
                try:
                    qp = int(qp_raw) if qp_raw is not None else None
                except (TypeError, ValueError):
                    qp = None
                if qp is not None and 1 <= qp <= 3 and qp != self._qualifying_part:
                    self._qualifying_part = qp
                    self._bus.emit("qualifyingPart", qp, clock_time)
                    changed = True

        if changed:
            self._emit(clock_time)

    def _is_valid_time(self, utc: Optional[datetime]) -> bool:
        """Is valid time."""
        if utc is None:
            return True
        if self._first_valid_time is None:
            self._first_valid_time = utc
            return True
        return utc >= self._first_valid_time - timedelta(hours=1)

    def _compute_badge(self) -> str:
        name = self._session_name or ""
        initials = "".join(w[0] for w in name.split() if w).upper()
        if self._session_type == "Practice":
            return f"FP{self._session_number}" if self._session_number else "FP"
        if self._session_type == "Qualifying":
            return f"{initials}{self._qualifying_part}" if self._qualifying_part >= 1 else initials
        if self._session_type == "Race":
            return initials
        return ""

    def _emit(self, clock_time: datetime) -> None:
        if self._meeting_name and self._meeting_name != self._last_meeting_name:
            self._last_meeting_name = self._meeting_name
            self._bus.emit("meetingName", self._meeting_name, clock_time)

        circuit = _normalize_circuit(self._circuit)
        if circuit and circuit != self._last_circuit:
            self._last_circuit = circuit
            self._bus.emit("trackCircuit", circuit, clock_time)

        badge = self._compute_badge()
        if badge and badge != self._last_badge:
            self._last_badge = badge
            self._bus.emit("sessionBadge", badge, clock_time)

        info = {
            "sessionType": self._session_type,
            "sessionName": self._session_name,
            "sessionNumber": self._session_number,
            "qualifyingPart": self._qualifying_part,
            "gmtOffset": self._gmt_offset,
            "startDate": self._start_date,
            "sessionStatus": self._session_status,
        }
        if info != self._last_session_info:
            self._last_session_info = info
            self._bus.emit("sessionInfo", info, clock_time)

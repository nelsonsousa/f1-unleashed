"""Headless."""

import asyncio
import logging

from app.processing.file_reader import load_session_info_from_live_jsonl, parse_scheduled_start_utc
from app.processing.preprocessor import SessionPreProcessor
from app.processing.session import session_manager

logger = logging.getLogger(__name__)


class HeadlessProcessing:
    def __init__(self, manager=session_manager):
        self._manager = manager
        self._jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def status(self, session_name: str) -> dict:
        job = self._jobs.get(session_name)
        if job is None:
            return {"session": session_name, "state": "none"}
        pre = job.get("_pre") if job["state"] == "running" else None
        messages = pre._message_count if pre is not None else job.get("messages", 0)
        return {"session": session_name, "state": job["state"], "messages": messages, "error": job.get("error")}

    def start(self, session_name: str) -> dict:
        if self._jobs.get(session_name, {}).get("state") == "running":
            return self.status(session_name)
        if session_name in self._manager._engines:
            raise RuntimeError(f"{session_name} is open in a session engine")
        path = self._manager._find_session_path(session_name)
        if not path:
            raise ValueError(f"Session not found: {session_name}")
        info = load_session_info_from_live_jsonl(path)
        pre = SessionPreProcessor(path, self._manager._infer_session_type(path),
                                  scheduled_start_utc=parse_scheduled_start_utc(info))
        self._jobs[session_name] = {"state": "running", "_pre": pre}
        self._tasks[session_name] = asyncio.create_task(self._run(session_name, pre))
        logger.info("Headless processing started for %s", session_name)
        return self.status(session_name)

    async def _run(self, session_name: str, pre: SessionPreProcessor) -> None:
        job = self._jobs[session_name]
        try:
            await pre.run(force=True)
            job["state"] = "failed" if pre.failed else "complete"
            if pre.failed:
                job["error"] = "pre-processing failed"
        except BaseException as e:
            logger.exception("Headless processing failed for %s", session_name)
            job["state"] = "failed"
            job["error"] = str(e) or type(e).__name__
        finally:
            job["messages"] = pre._message_count
            pre.close()
            logger.info("Headless processing %s for %s: %d messages", job["state"], session_name, job["messages"])


headless = HeadlessProcessing()

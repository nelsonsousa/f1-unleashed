import asyncio
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets
from fastapi.testclient import TestClient

from app import settings
from app.main import app
from app.processing import preprocessor
from app.processing import session as session_module
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.publisher_processor import PublisherProcessor

KEY = "f1u" + "_synthetic-test-value"
OTHER = "f1u" + "_second-test-value"
SESSION = Path("/data/cache/2026/Silverstone_2026-07-05/SprintQualifying")
URL = "/api/v1/settings"


class Publisher:
    def __init__(self, close_code=None):
        self.close_code = close_code
        self.headers = []
        self.paths = []

    async def handler(self, ws):
        self.headers.append(ws.request.headers.get("Authorization"))
        self.paths.append(ws.request.path)
        if self.close_code:
            await ws.close(self.close_code)
            return
        await ws.send(json.dumps({"topic": "state:status", "data": {"finished": True}}))

    async def __aenter__(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def text(self):
        return "\n".join(logging.Formatter().format(r) for r in self.records)


def patched(url, key, live=False):
    values = {"ds.url": url, "ds.key": key}
    capture = mock.Mock()
    capture.is_capturing_path.return_value = live
    return (mock.patch.object(settings, "get", side_effect=lambda p, d=None: values.get(p, d)),
            mock.patch("app.services.live_capture.live_capture", capture))


async def run_feed(publisher, key, live=False):
    proc = PublisherProcessor(SessionMessageBus(), "qualifying", SESSION)
    get, capture = patched(publisher.url, key, live)
    with get, capture:
        proc.subscribe()
    await asyncio.wait_for(proc._ended.wait(), 5)
    return proc


class Feed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.log = Records()
        root = logging.getLogger()
        level = root.level
        root.addHandler(self.log)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, self.log)
        self.addCleanup(session_module.publisher_key_rejected.clear)
        engines = mock.patch.object(session_module.session_manager, "_engines", {})
        engines.start()
        self.addCleanup(engines.stop)

    async def test_the_key_goes_in_the_header_and_not_in_the_url_or_log(self):
        async with Publisher() as pub:
            proc = await run_feed(pub, f"  {KEY}\n")
        self.assertEqual(pub.headers, [f"Bearer {KEY}"])
        self.assertNotIn(KEY, pub.paths[0])
        self.assertNotIn(KEY, self.log.text())
        self.assertEqual(proc.session_meta(), {"publisher_key_rejected": "0"})

    async def test_no_key_or_an_unusable_one_sends_no_header(self):
        for key in ("", None, "two words", "bad\nvalue"):
            async with Publisher() as pub:
                await run_feed(pub, key)
            self.assertEqual(pub.headers, [None], repr(key))

    async def test_4401_ends_the_wait_logs_once_without_the_key_and_does_not_retry(self):
        for live in (False, True):
            self.log.records.clear()
            async with Publisher(close_code=4401) as pub:
                proc = await run_feed(pub, KEY, live)
                await asyncio.sleep(0.2)
            self.assertEqual(len(pub.paths), 1)
            self.assertFalse(proc.pending_work)
            errors = [r for r in self.log.records if r.levelno >= logging.ERROR]
            self.assertEqual(len(errors), 1, self.log.text())
            self.assertIn("access key", errors[0].getMessage())
            self.assertNotIn(KEY, self.log.text())
            self.assertIn(SESSION, session_module.publisher_key_rejected)
            self.assertEqual(proc.session_meta(), {"publisher_key_rejected": "1"})

    async def test_a_refused_redirect_releases_the_wait_and_the_key_goes_nowhere_else(self):
        async with Publisher() as target:
            def redirect(connection, request):
                response = connection.respond(302, "")
                response.headers["Location"] = target.url.replace("http", "ws") + request.path
                return response

            async with websockets.serve(target.handler, "127.0.0.1", 0, process_request=redirect) as front:
                front_url = f"http://127.0.0.1:{front.sockets[0].getsockname()[1]}"
                proc = await run_feed(mock.Mock(url=front_url), KEY)
                await asyncio.sleep(0.2)
        self.assertFalse(proc.pending_work)
        self.assertEqual(target.headers, [])
        errors = [r for r in self.log.records if r.levelno >= logging.ERROR]
        self.assertEqual(len(errors), 1, self.log.text())
        self.assertIn("redirect", errors[0].getMessage())
        self.assertNotIn(KEY, self.log.text())
        self.assertEqual(proc.session_meta(), {"publisher_key_rejected": "1"})
        self.assertNotIn(SESSION, session_module.publisher_key_rejected)

    async def test_another_http_failure_is_retried_not_treated_as_a_rejected_key(self):
        def unavailable(connection, request):
            return connection.respond(503, "")

        async with websockets.serve(None, "127.0.0.1", 0, process_request=unavailable) as front:
            proc = PublisherProcessor(SessionMessageBus(), "qualifying", SESSION)
            proc._url = f"ws://127.0.0.1:{front.sockets[0].getsockname()[1]}/feed"
            self.assertFalse(await proc._connect(websockets))
        self.assertFalse(proc._ended.is_set())

    async def test_another_close_code_is_not_reported_as_a_rejected_key(self):
        proc = PublisherProcessor(SessionMessageBus(), "qualifying", SESSION)
        async with Publisher(close_code=1011) as pub:
            proc._url = pub.url.replace("http", "ws")
            self.assertFalse(await proc._connect(websockets))
        self.assertNotIn(SESSION, session_module.publisher_key_rejected)

    async def test_the_next_session_loaded_uses_the_changed_key(self):
        async with Publisher() as pub:
            await run_feed(pub, KEY)
            await run_feed(pub, OTHER)
        self.assertEqual(pub.headers, [f"Bearer {KEY}", f"Bearer {OTHER}"])


class Telling(unittest.IsolatedAsyncioTestCase):
    async def test_clients_of_that_session_only_are_told(self):
        self.addCleanup(session_module.publisher_key_rejected.clear)
        manager = session_module.SessionManager("/data/cache")
        here = mock.Mock(_session_path=SESSION, _broadcast=mock.AsyncMock())
        elsewhere = mock.Mock(_session_path=SESSION.parent / "Race", _broadcast=mock.AsyncMock())
        manager._engines = {"a": here, "b": elsewhere}
        await manager.report_key_rejected(SESSION)
        here._broadcast.assert_awaited_once_with(
            {"topic": "publisherStatus", "data": {"keyRejected": True}})
        elsewhere._broadcast.assert_not_awaited()


class Replaying(unittest.IsolatedAsyncioTestCase):
    async def build_then_reopen(self, close_code):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(session_module.publisher_key_rejected.clear)
        sess = Path(tmp.name) / "2026" / "Silverstone_2026-07-05" / "SprintQualifying"
        sess.mkdir(parents=True)
        lines = [{"Type": "Heartbeat", "DateTime": f"2026-07-03T15:30:0{i}.000Z",
                  "Json": {"Utc": f"2026-07-03T15:30:0{i}.000Z"}} for i in range(5)]
        (sess / "live.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
        async with Publisher(close_code=close_code) as pub:
            get, capture = patched(pub.url, KEY)
            with get, capture, \
                    mock.patch("app.processing.database.transient_db_path",
                               return_value=Path(tmp.name) / "session.db"), \
                    mock.patch("app.processing.preprocessor.run_end_of_session_analysis", new=mock.AsyncMock()):
                build = preprocessor.SessionPreProcessor(sess, "qualifying")
                await asyncio.wait_for(build.run(), 30)
                build.close()
                engine = session_module.SessionEngine(sess, "x", "qualifying")
                await engine.start()
                rebuilt = engine._preprocess_task is not None
                if rebuilt:
                    await asyncio.wait_for(engine._preprocess_task, 30)
                ws = mock.AsyncMock()
                await engine.add_client(ws)
                sent = [json.loads(c.args[0])["topic"] for c in ws.send_text.await_args_list]
                await engine.stop()
        return rebuilt, sent

    async def test_a_rejected_replay_finishes_tells_a_later_client_and_is_built_again(self):
        rebuilt, sent = await self.build_then_reopen(4401)
        self.assertTrue(rebuilt)
        self.assertIn("publisherStatus", sent)

    async def test_an_accepted_replay_is_reused_and_says_nothing(self):
        rebuilt, sent = await self.build_then_reopen(None)
        self.assertTrue(rebuilt)
        self.assertNotIn("publisherStatus", sent)


class Api(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for name, value in (("DATA_HOME", home), ("SETTINGS_FILE", home / "settings.json"), ("_cache", None)):
            p = mock.patch.object(settings, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(app)

    def put(self, ds):
        return self.client.put(URL, json={"ds": ds})

    def test_the_stored_key_is_never_returned(self):
        self.assertEqual(self.client.get(URL).json()["ds"], {"url": "", "keySet": False})
        saved = self.put({"key": f" {KEY} "})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(settings.get("ds.key"), KEY)
        got = self.client.get(URL)
        for response in (saved, got):
            self.assertNotIn(KEY, response.text)
            self.assertTrue(response.json()["ds"]["keySet"])
        self.assertEqual(settings.get("ds.key"), KEY)

    def test_empty_keeps_the_key_and_null_clears_it(self):
        self.put({"key": KEY})
        for ds in ({"key": ""}, {"key": "   "}, {}):
            self.assertTrue(self.put(ds).json()["ds"]["keySet"], ds)
            self.assertEqual(settings.get("ds.key"), KEY)
        self.assertFalse(self.put({"key": None}).json()["ds"]["keySet"])
        self.assertEqual(settings.get("ds.key"), "")

    def test_a_refused_key_is_not_echoed_and_ds_url_stays_read_only(self):
        bad = self.put({"key": f"{KEY} {OTHER}"})
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn(KEY, bad.text)
        self.assertEqual(self.put({"url": "http://example.invalid"}).status_code, 400)
        self.assertEqual(self.put({"keySet": True}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

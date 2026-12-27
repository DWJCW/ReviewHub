from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from reviewhub import diagnostics, private
from tests import test_gateway as gateway


class RequestLog(unittest.IsolatedAsyncioTestCase):
    setUp = gateway.GatewayTests.setUp
    call = gateway.GatewayTests.call

    async def test_only_categories_codes_and_timings(self):
        log = self.app.diagnostics = diagnostics.Diagnostics(self.app.store.path.parent)
        await self.call("/?doc=confidential", headers={b"cookie": b"secret"})
        await self.call("/api/docs/confidential", method="SECRET")
        await self.call("/api/docs/test/comments", "POST", (b"secret",))
        await self.call(disconnect=True)
        with patch("reviewhub.gateway._TIMEOUT", 0.01):
            await self.call(chunks=())
        with patch.object(self.app.store, "list_docs", side_effect=RuntimeError("sensitive")):
            await self.call()
        log.request("GET", "/api/docs/confidential", 200, "response", 1000)
        access = next(log.directory.glob("access-*")).read_text()
        issues = next(log.directory.glob("issues-*")).read_text()
        for value in ("confidential", "secret", "sensitive", "private", gateway.HOST, gateway.LOGIN):
            self.assertNotIn(value, (access + issues).lower())
        self.assertEqual(json.loads(access)["route"], "home")
        rows = [json.loads(line) for line in issues.splitlines()]
        self.assertEqual([r["status"] for r in rows], [405, 400, None, 408, 500, 200])
        self.assertEqual(rows[2]["outcome"], "disconnect")
        self.assertEqual(rows[-1]["route"], "api/docs")
        self.assertEqual(rows[-1]["ms"], 1000)

    async def test_logging_failure_does_not_change_response(self):
        log = self.app.diagnostics = diagnostics.Diagnostics(self.app.store.path.parent)
        log.directory.symlink_to(self.app.store.path.parent, target_is_directory=True)
        with patch("sys.stderr", new_callable=StringIO) as err:
            for _ in range(2):
                self.assertEqual((await self.call())[0], 200)
            self.assertEqual(err.getvalue(), "ReviewHub diagnostics unavailable\n")
        self.assertFalse(list(log.directory.glob("*.jsonl")))


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = diagnostics.Diagnostics(self.root)
        self.directory = self.log.directory

    def test_rotation_across_restarts_and_calendar_cleanup(self):
        with patch.object(diagnostics, "_LIMIT", 90):
            for i in range(5):
                diagnostics.Diagnostics(self.root).write("access", index=i)
        current = next(self.directory.glob("*.jsonl"))
        previous = Path(str(current) + ".1")
        self.assertEqual(set(self.directory.iterdir()), {current, previous})
        self.assertEqual(json.loads(current.read_text())["index"], 4)
        self.assertEqual(json.loads(previous.read_text())["index"], 3)
        self.assertEqual(current.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        today = datetime.now(timezone.utc).date()
        keep = ["notes.jsonl", f"issues-{today-timedelta(days=6)}.jsonl.1",
                f"access-{today-timedelta(days=2)}.jsonl"]
        drop = [f"access-{today-timedelta(days=3)}.jsonl.1",
                f"issues-{today-timedelta(days=7)}.jsonl", "network-2000-01-01.jsonl"]
        for name in keep + drop:
            (self.directory / name).touch()
        self.log.write("network", gateway=False)
        for name in keep + drop:
            self.assertEqual((self.directory / name).exists(), name in keep)

    def test_independent_status_and_no_raw_tailscale_data(self):
        info = {"BackendState": "Running", "Health": ["private error"],
                "Self": {"Online": True, "DNSName": gateway.HOST + "."}}
        route = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:12345"}}}
        cfg = {"Foreground": {"id": {"Web": {gateway.HOST + ":443": route}}}}
        with (patch.object(private, "DATA", self.root),
              patch("reviewhub.control.request", side_effect=["https://" + gateway.HOST, OSError(), OSError()]),
              patch.object(private, "status", side_effect=[info, info, subprocess.TimeoutExpired("secret", 1)]),
              patch("subprocess.check_output", side_effect=[json.dumps(cfg), "null"])):
            for _ in range(3):
                self.assertEqual(diagnostics.sample(), 0)
        raw = next(self.directory.glob("network-*")).read_text()
        for secret in ("private", "secret", "12345", gateway.HOST):
            self.assertNotIn(secret, raw)
        states = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([s["gateway"] for s in states], [True, False, False])
        self.assertEqual([s["https_route"] for s in states], [True, False, None])
        self.assertEqual([s["tailscale"] for s in states], ["warning", "warning", "unavailable"])

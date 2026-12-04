"""Tests for the Sessions tab API (session revive, story 4).

engine.sessions_revive._run is the one seam to the governance CLIs; it is replaced
by a stub that serves canned NDJSON for `list` and records argv for the verbs.
The HTTP layer under test is real: create_server on port 0.
"""

import json
import subprocess
import threading
import unittest
import urllib.error
import urllib.request

from engine import sessions_revive as sr
from engine.api import create_server
from engine.db import UsageDB
from engine.poller import TokenHolder

ROW = {"session_id": "s-tagged", "agent8": "abcd1234", "live": False, "project": "00_Governance",
       "epic": None, "capability": None, "queued_count": 1, "wake_count": 1, "outcome": "open",
       "pinned": False, "listed": True}


class Stub:
    def __init__(self):
        self.calls, self.argv_tail, self.argv_full = [], [], []
        self.fail_next = False

    def __call__(self, args, timeout=60):
        self.argv_full.append(list(args))
        if args[0] == "dagu":
            return subprocess.CompletedProcess(args, 0, "enqueued\n", "")
        tail = list(args[2:])          # [python, ledger.py, verb, ...]
        self.argv_tail.append(tail)
        self.calls.append(tail[0])
        if self.fail_next:
            self.fail_next = False
            return subprocess.CompletedProcess(args, 3, "", "session-ledger: no concord.db\n")
        if tail[0] == "list":
            return subprocess.CompletedProcess(args, 0, json.dumps(ROW) + "\n", "")
        return subprocess.CompletedProcess(args, 0, tail[1] + "\n", "")


class TestSessionsReviveAPI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.db = UsageDB(":memory:")
        cls.server = create_server(cls.db, TokenHolder("test-token"), port=0, host="127.0.0.1")
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.db.close()

    def setUp(self):
        self.stub = Stub()
        self._orig_run = sr._run
        sr._run = self.stub
        sr.invalidate()

    def tearDown(self):
        sr._run = self._orig_run
        sr.invalidate()

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base_url + path) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def _post(self, path, payload):
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self.base_url + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_get_rows_parses_ndjson_and_caches(self):
        status, body = self._get("/api/sessions-revive")
        self.assertEqual(status, 200)
        self.assertEqual(body["rows"][0]["session_id"], "s-tagged")
        self.assertFalse(body["stale"])
        self._get("/api/sessions-revive")
        self.assertEqual(self.stub.calls.count("list"), 1)

    def test_post_pin_calls_ledger_with_line(self):
        status, body = self._post("/api/sessions-revive/pin", {"session_id": "s1", "outcome_line": "walk-back"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn(["pin", "s1", "--outcome=walk-back"], self.stub.argv_tail)

    def test_pin_outcome_starting_with_dash_stays_one_argument(self):
        self._post("/api/sessions-revive/pin", {"session_id": "s1", "outcome_line": "- review the PR"})
        self.assertIn(["pin", "s1", "--outcome=- review the PR"], self.stub.argv_tail)

    def test_post_without_json_content_type_is_415(self):
        req = urllib.request.Request(self.base_url + "/api/sessions-revive/wake", method="POST",
                                     data=json.dumps({"session_id": "s1"}).encode(),
                                     headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 415)
        self.assertEqual(self.stub.argv_full, [])

    def test_post_wake_enqueues_dag(self):
        status, _ = self._post("/api/sessions-revive/wake", {"session_id": "s1"})
        self.assertEqual(status, 200)
        self.assertIn(["dagu", "enqueue", "session-revive", "--", "SESSION=s1"], self.stub.argv_full)

    def test_post_without_session_id_is_400(self):
        self.assertEqual(self._post("/api/sessions-revive/reached", {})[0], 400)

    def test_failed_list_returns_stale_rows(self):
        self._get("/api/sessions-revive")
        self.stub.fail_next = True
        status, body = self._get("/api/sessions-revive?force=1")
        self.assertEqual(status, 200)
        self.assertTrue(body["stale"])
        self.assertEqual(body["rows"][0]["session_id"], "s-tagged")
        self.assertIn("no concord.db", body["error"])


if __name__ == "__main__":
    unittest.main()

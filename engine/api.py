"""HTTP API layer for the token budget engine.

Serves JSON endpoints and the dashboard HTML on 127.0.0.1.
"""

import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import sessions_revive
from engine.codeburn import get_codeburn_report
from engine.db import UsageDB
from engine.pe_poller import get_current_pe_status
from engine.poller import USAGE_STALE_AFTER, TokenHolder, get_current_status
from engine.providers import get_overview
from engine.sessions import get_token_history
from engine.watchdog import Watchdog

_START_TIME = time.monotonic()

_RANGE_DAYS = {
    "7d": 7,
    "30d": 30,
    "52w": 364,
    "all": 355,
}

_DASHBOARD_PATH = os.path.join(os.path.dirname(__file__), "dashboard.html")

# Default on-disk locations for Habits tab artifacts (US-TB-01)
_DEFAULT_CLASSIFICATION_PATH = (
    Path(__file__).parent / "data" / "prompt-classification.json"
)
# Derive the Claude Code project slug from the current machine rather than
# hardcoding a username — the slug is the projects path with "/" -> "-".
_PROJECT_SLUG = str(Path.home() / "projects").replace("/", "-")
_DEFAULT_PATTERNS_YAML_PATH = (
    Path.home()
    / ".claude"
    / "projects"
    / _PROJECT_SLUG
    / "memory"
    / "prompt-patterns.yaml"
)

# In-memory dashboard cache — avoid re-reading 2500-line HTML on every request
_dashboard_cache: bytes | None = None
_dashboard_mtime: float = 0.0

# PE kick rate-limit tracker (US-PESUP-ENGINE-01). The server is a
# ThreadingHTTPServer, so the check-and-set below must stay under this lock.
_pe_kick_lock = threading.Lock()
_pe_kick_last_ts: dict = {}  # instance_name -> monotonic ts of last kick
_PE_KICK_RATE_LIMIT_S = 60


def _row_to_dict(row) -> dict:
    """Convert a sqlite3.Row to a plain dict."""
    return {k: row[k] for k in row.keys()}


def _json_response(handler: BaseHTTPRequestHandler, data: dict, status: int = 200) -> None:
    """Send a JSON response with CORS headers."""
    body = json.dumps(data).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


# ── Habits-tab helpers (US-TB-01) ───────────────────────────

def _resolve_skill_dirs():
    """Return existing skill/command dirs for skill-existence lookup."""
    base = [
        Path.home() / ".claude" / "skills",
        Path.home() / ".claude" / "commands",
    ]
    return [p for p in base if p.exists()]


def _load_patterns_info(yaml_path):
    """Return {pattern_id: {intent, type}} — empty on any failure.

    Lazy-imports engine.patterns so a missing/in-flight module does not break
    unrelated endpoints (chunk 2A owns engine.patterns).
    """
    try:
        from engine.patterns import load_patterns
    except ImportError:
        return {}
    try:
        patterns = load_patterns(yaml_path)
    except Exception:
        return {}
    return {
        p["id"]: {"intent": p.get("intent", ""), "type": p.get("type", "")}
        for p in patterns
    }


def _append_pattern_yaml(yaml_path, entry):
    """Append a pattern entry to the YAML file atomically.

    File is created with `{"patterns": []}` if missing.
    """
    import yaml as _yaml
    p = Path(yaml_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        doc = _yaml.safe_load(p.read_text()) or {}
    else:
        doc = {}
    patterns = doc.get("patterns") or []
    patterns.append(entry)
    doc["patterns"] = patterns

    tmp = tempfile.NamedTemporaryFile(
        mode="w", dir=str(p.parent), delete=False, suffix=".tmp"
    )
    try:
        _yaml.safe_dump(doc, tmp, sort_keys=False)
        tmp.flush()
        tmp.close()
        Path(tmp.name).replace(p)
    except Exception:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def _usage_age_seconds() -> float | None:
    """Seconds since the usage numbers in /api/status were fetched, or None if there are none."""
    updated_at = get_current_status().get("updated_at")
    if not updated_at:
        return None
    try:
        fetched = datetime.fromisoformat(updated_at)
    except (TypeError, ValueError):
        return None
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return round((datetime.now(timezone.utc) - fetched).total_seconds(), 1)


def _make_handler_class(
    db: UsageDB,
    token_holder: TokenHolder,
    classification_path: Path,
    patterns_yaml_path: Path,
    pe_instances: list | None = None,
    watchdog: Watchdog | None = None,
):
    """Create a Handler class with a reference to the database and token holder."""
    pe_instances = pe_instances or []

    class Handler(BaseHTTPRequestHandler):

        def log_message(self, format, *args):  # noqa: A002
            """Suppress default stderr logging."""

        def finish(self):
            # Each request runs in its own thread with its own db connection.
            # Left open, they ran the engine out of file descriptors in 3 hours.
            try:
                super().finish()
            finally:
                db.release()

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = urllib.parse.parse_qs(parsed.query)

            if path == "/":
                self._serve_dashboard()
            elif path == "/api/health":
                self._handle_health()
            elif path == "/api/status":
                self._handle_status()
            elif path == "/api/history":
                self._handle_history(query)
            elif path == "/api/token-history":
                self._handle_token_history()
            elif path == "/api/codeburn":
                self._handle_codeburn(query)
            elif path == "/api/prompts":
                self._handle_prompts()
            elif path == "/api/prompts/unmatched":
                self._handle_unmatched(query)
            elif path == "/api/overview":
                self._handle_overview(query)
            elif path == "/pe/status":
                self._handle_pe_status()
            elif path == "/api/sessions-revive":
                force = query.get("force", ["0"])[0] == "1"
                _json_response(self, sessions_revive.fetch_rows(force=force))
            else:
                _json_response(self, {"error": "Not found"}, 404)

        def do_POST(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            if path == "/api/token":
                self._handle_token_update()
            elif path == "/api/prompts/classify":
                self._handle_classify()
            elif path == "/api/prompts/dry-run":
                self._handle_dry_run()
            elif path == "/api/prompts/pattern":
                self._handle_add_pattern()
            elif path.startswith("/pe/"):
                self._handle_pe_control(path)
            elif path.startswith("/api/sessions-revive/"):
                self._handle_sessions_revive(path.rsplit("/", 1)[1])
            else:
                _json_response(self, {"error": "Not found"}, 404)

        def _handle_sessions_revive(self, verb: str):
            """POST /api/sessions-revive/{pin,unpin,reached,wake} — {session_id, outcome_line?}."""
            if verb not in ("pin", "unpin", "reached", "wake"):
                _json_response(self, {"error": "Not found"}, 404)
                return
            # application/json forces a CORS preflight, which this server never answers,
            # so another site's page cannot fire a wake (a text/plain POST needs none).
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                _json_response(self, {"error": "Content-Type must be application/json"}, 415)
                return
            data, err = self._read_json_body()
            if err:
                return
            session_id = data.get("session_id") if isinstance(data, dict) else None
            if not sessions_revive.valid_session_id(session_id):
                _json_response(self, {"error": "missing or invalid 'session_id'"}, 400)
                return
            if verb == "pin":
                line = " ".join(str(data.get("outcome_line") or "").split())[:200]
                if not line:
                    _json_response(self, {"error": "missing 'outcome_line'"}, 400)
                    return
                result = sessions_revive.pin(session_id, line)
            else:
                result = getattr(sessions_revive, verb)(session_id)
            _json_response(self, result, 200 if result["ok"] else 502)

        def _serve_dashboard(self):
            global _dashboard_cache, _dashboard_mtime
            try:
                mtime = os.path.getmtime(_DASHBOARD_PATH)
                if _dashboard_cache is None or mtime != _dashboard_mtime:
                    with open(_DASHBOARD_PATH, "r", encoding="utf-8") as f:
                        _dashboard_cache = f.read().encode("utf-8")
                    _dashboard_mtime = mtime
                body = _dashboard_cache  # one read: another thread may swap the global
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except FileNotFoundError:
                _json_response(self, {"error": "Dashboard not found"}, 404)

        def _handle_health(self):
            # Stays HTTP 200 when degraded: the Swift app spawns a second engine
            # unless this answers 200.
            uptime = round(time.monotonic() - _START_TIME, 1)
            workers = watchdog.status() if watchdog else {}
            usage_age = _usage_age_seconds()
            # No numbers at all is fine only while the first poll can still land.
            if usage_age is None:
                usage_fresh = uptime <= USAGE_STALE_AFTER
            else:
                usage_fresh = usage_age <= USAGE_STALE_AFTER
            healthy = all(w["alive"] for w in workers.values()) and usage_fresh
            _json_response(self, {
                "status": "ok" if healthy else "degraded",
                "uptime_seconds": uptime,
                "token_needs_refresh": token_holder.needs_refresh,
                "usage_age_seconds": usage_age,
                "workers": workers,
            })

        def _read_json_body(self):
            """Read & parse a JSON POST body. Returns (data, err_response_sent)."""
            content_length = int(self.headers.get("Content-Length", 0))
            if content_length == 0:
                _json_response(self, {"error": "Missing body"}, 400)
                return None, True
            body = self.rfile.read(content_length)
            try:
                return json.loads(body), False
            except (json.JSONDecodeError, ValueError):
                _json_response(self, {"error": "Invalid JSON"}, 400)
                return None, True

        def _handle_token_update(self):
            data, err = self._read_json_body()
            if err:
                return
            new_token = (data.get("token") or "").strip()
            if not new_token:
                _json_response(self, {"error": "Missing 'token' field"}, 400)
                return
            token_holder.token = new_token
            _json_response(self, {"status": "ok", "token_refreshed": True})

        def _handle_status(self):
            status = get_current_status()
            if not status:
                _json_response(self, {"error": "No data yet"}, 503)
                return
            _json_response(self, status)

        # ── PE supervisor endpoints (US-PESUP-ENGINE-01) ────────

        def _handle_pe_status(self):
            live_status = get_current_pe_status()
            instances_out = []
            for inst in pe_instances:
                s = live_status.get(inst.name, {
                    "reachable": False, "counts": {}, "oldest_claimable_queued_s": 0,
                    "stalled": False, "recent_terminal": [],
                    "cost": {"d24h_usd": 0.0, "calls": 0, "available": False},
                    "budget": {"target_24h_usd": inst.budget_24h_usd, "crossed": False},
                    "last_poll": None,
                })
                instances_out.append({"name": inst.name, **s})
            # SQLite stores active as 0/1; the wire contract is a JSON boolean
            # (the Swift client decodes Bool — an int here fails its whole
            # PEStatus decode).
            active_alerts = [
                {**_row_to_dict(r), "active": bool(r["active"])}
                for r in db.get_active_pe_alerts()
            ]
            recent_ops = [_row_to_dict(r) for r in db.get_recent_pe_ops(limit=10)]
            _json_response(self, {
                "instances": instances_out,
                "alerts": active_alerts,
                "ops": recent_ops,
            })

        _PE_RETRY_RE = re.compile(r"^/pe/([^/]+)/jobs/([^/]+)/retry$")
        _PE_KICK_RE = re.compile(r"^/pe/([^/]+)/worker/kick$")

        def _handle_pe_control(self, path: str):
            retry_match = self._PE_RETRY_RE.match(path)
            kick_match = self._PE_KICK_RE.match(path)

            if retry_match:
                instance_name, job_id = retry_match.groups()
                self._dispatch_pe_retry(instance_name, job_id)
            elif kick_match:
                instance_name = kick_match.group(1)
                self._dispatch_pe_kick(instance_name)
            else:
                _json_response(self, {"error": "Not found"}, 404)

        def _find_pe_instance(self, name: str):
            return next((i for i in pe_instances if i.name == name), None)

        def _dispatch_pe_retry(self, instance_name: str, job_id: str):
            instance = self._find_pe_instance(instance_name)
            if instance is None:
                _json_response(self, {"error": f"unknown instance '{instance_name}'"}, 404)
                return
            # Spec (design line 222): preflight 404s if the target isn't in
            # the cached recent_terminal list — this is the engine's own
            # cached view from the last poll, NOT a fresh PE call (that
            # would reintroduce the blocking-request problem controls exist
            # to avoid). A job real-but-not-yet-polled is a narrow race,
            # acceptable per the design's async-preflight contract.
            cached_status = get_current_pe_status().get(instance_name, {})
            recent_terminal = cached_status.get("recent_terminal", [])
            known_job_ids = {j["job_id"] for j in recent_terminal}
            if job_id not in known_job_ids:
                _json_response(self, {"error": f"job '{job_id}' not in recent_terminal"}, 404)
                return
            op_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            db.insert_pe_op_log(op_id=op_id, instance=instance_name, kind="retry",
                                 target=job_id, state="pending", detail=None, ts=now)
            thread = threading.Thread(
                target=_run_pe_retry_op, args=(instance, job_id, op_id, db), daemon=True
            )
            thread.start()
            _json_response(self, {"accepted": True, "op_id": op_id}, 202)

        def _dispatch_pe_kick(self, instance_name: str):
            instance = self._find_pe_instance(instance_name)
            if instance is None:
                _json_response(self, {"error": f"unknown instance '{instance_name}'"}, 404)
                return
            with _pe_kick_lock:
                last = _pe_kick_last_ts.get(instance_name, 0.0)
                if time.monotonic() - last < _PE_KICK_RATE_LIMIT_S:
                    _json_response(self, {"error": "rate_limited"}, 429)
                    return
                _pe_kick_last_ts[instance_name] = time.monotonic()
            op_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            running_at_kick = get_current_pe_status().get(instance_name, {}).get("counts", {}).get("running", 0)
            db.insert_pe_op_log(op_id=op_id, instance=instance_name, kind="kick",
                                 target=None, state="pending",
                                 detail=json.dumps({"running_at_kick": running_at_kick}), ts=now)
            thread = threading.Thread(
                target=_run_pe_kick_op, args=(instance, op_id, db), daemon=True
            )
            thread.start()
            _json_response(self, {"accepted": True, "op_id": op_id}, 202)

        def _handle_token_history(self):
            data = get_token_history()
            _json_response(self, data)

        def _handle_codeburn(self, query: dict):
            range_key = query.get("range", ["7d"])[0]
            days = _RANGE_DAYS.get(range_key, 7)
            origin = query.get("origin", ["all"])[0]
            if origin not in ("human", "sdk", "all"):
                origin = "all"
            data = get_codeburn_report(days, origin)
            _json_response(self, data)

        def _handle_history(self, query: dict):
            range_key = query.get("range", ["7d"])[0]
            days = _RANGE_DAYS.get(range_key, 7)
            since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

            snapshots = [_row_to_dict(r) for r in db.get_snapshots_since(since)]

            # Normalize cycle peaks: JS expects peak_util (use seven_day peak)
            raw_cycles = [_row_to_dict(r) for r in db.get_cycle_peaks()]
            cycles = []
            for c in raw_cycles:
                c["peak_util"] = c.get("peak_seven_day", 0)
                cycles.append(c)

            # Normalize weekday averages: JS expects {Mon: <number>, ...}
            # SQLite strftime('%w') returns 0=Sun, 1=Mon, ..., 6=Sat
            _WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
            weekday_rows = db.get_weekday_averages(since)
            weekday_avg = {}
            for r in weekday_rows:
                day_name = _WEEKDAY_NAMES[r["weekday"]]
                weekday_avg[day_name] = r["avg_seven_day"]

            _json_response(self, {
                "version": 1,
                "snapshots": snapshots,
                "cycles": cycles,
                "weekday_avg": weekday_avg,
            })

        # ── Habits tab endpoints (US-TB-01) ─────────────────

        def _handle_prompts(self):
            """GET /api/prompts — ranked patterns split into everyday/case_by_case.

            Adds `skill_candidate` flag when:
              count_30d >= 3 AND not is_structured AND no matching skill dir.
            """
            from engine.classification import load_classification

            ranked = db.get_ranked_prompts(today=date.today().isoformat())
            cls = load_classification(classification_path)
            patterns_info = _load_patterns_info(patterns_yaml_path)
            skill_dirs = _resolve_skill_dirs()

            everyday, case_by_case = [], []
            for row in ranked:
                # _machinery is a sentinel for IDE/task-notification/image noise.
                # It lives in the DB so unmatched coverage stays honest but must
                # never surface on the dashboard.
                if row["pattern_id"] == "_machinery":
                    continue
                info = patterns_info.get(row["pattern_id"], {})
                has_skill = any(
                    (d / row["pattern_id"]).exists()
                    or (d / f"{row['pattern_id']}.md").exists()
                    for d in skill_dirs
                )
                skill_candidate = (
                    row["count_30d"] >= 3
                    and not row["is_structured"]
                    and not has_skill
                )
                item = {
                    "pattern_id": row["pattern_id"],
                    "intent": info.get("intent", ""),
                    "type": "structured" if row["is_structured"] else "unstructured",
                    "count_7d": row["count_7d"],
                    "count_30d": row["count_30d"],
                    "count_all": row["count_all"],
                    "has_skill": has_skill,
                    "skill_candidate": skill_candidate,
                }
                if row["pattern_id"] in cls["everyday"]:
                    everyday.append(item)
                else:
                    case_by_case.append(item)

            _json_response(
                self,
                {
                    "everyday": everyday,
                    "case_by_case": case_by_case,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                },
                200,
            )

        def _handle_overview(self, query: dict):
            """GET /api/overview?range=7d|30d|all — multi-provider budget snapshot.
            Cached in-memory (60s) with disk fallback (10min stale-while-revalidate)."""
            range_key = query.get("range", ["7d"])[0]
            days = _RANGE_DAYS.get(range_key, 7)
            _json_response(self, get_overview(days, range_key))

        def _handle_unmatched(self, query):
            """GET /api/prompts/unmatched — top excerpts with no regex match.

            Query params: ?limit=10&days=7. Groups identical excerpts, orders
            by hit count desc. Feeds the Habits tab's candidate-patterns panel.
            """
            try:
                limit = min(int(query.get("limit", ["10"])[0]), 100)
                days = min(int(query.get("days", ["7"])[0]), 365)
            except (TypeError, ValueError):
                _json_response(self, {"error": "bad limit or days"}, 400)
                return
            since = (date.today() - timedelta(days=days)).isoformat()
            rows = db._conn.execute(
                """
                SELECT text_excerpt, COUNT(*) AS hits, MAX(date) AS last_seen
                FROM prompt_unmatched
                WHERE date >= ?
                GROUP BY text_excerpt
                ORDER BY hits DESC, last_seen DESC
                LIMIT ?
                """,
                (since, limit),
            ).fetchall()
            items = [
                {"text_excerpt": r[0], "hits": r[1], "last_seen": r[2]}
                for r in rows
            ]
            _json_response(
                self,
                {"items": items, "window_days": days, "limit": limit},
                200,
            )

        def _handle_classify(self):
            """POST /api/prompts/classify — move pattern between sections."""
            from engine.classification import move_pattern

            data, err = self._read_json_body()
            if err:
                return
            pattern_id = data.get("pattern_id")
            section = data.get("section")
            if not pattern_id:
                _json_response(self, {"error": "missing 'pattern_id'"}, 400)
                return
            if not section:
                _json_response(self, {"error": "missing 'section'"}, 400)
                return
            try:
                result = move_pattern(classification_path, pattern_id, section)
            except ValueError as exc:
                _json_response(self, {"error": str(exc)}, 400)
                return
            _json_response(self, result, 200)

        def _handle_dry_run(self):
            """POST /api/prompts/dry-run — preview regex hits over last 7 days."""
            data, err = self._read_json_body()
            if err:
                return
            regex_src = data.get("regex")
            if not regex_src:
                _json_response(self, {"error": "missing 'regex'"}, 400)
                return
            try:
                regex = re.compile(regex_src)
            except re.error as exc:
                _json_response(self, {"error": f"bad regex: {exc}"}, 400)
                return

            # Last 7 days of unmatched text excerpts
            cutoff = (date.today() - timedelta(days=7)).isoformat()
            rows = db._conn.execute(
                "SELECT text_excerpt FROM prompt_unmatched WHERE date >= ?",
                (cutoff,),
            ).fetchall()

            hit_count = 0
            sample_matches = []
            for r in rows:
                text = r[0] if not isinstance(r, dict) else r["text_excerpt"]
                if regex.search(text):
                    hit_count += 1
                    if len(sample_matches) < 10:
                        sample_matches.append(text)

            _json_response(
                self,
                {
                    "hit_count": hit_count,
                    "sample_matches": sample_matches,
                    "window_days": 7,
                },
                200,
            )

        def _handle_add_pattern(self):
            """POST /api/prompts/pattern — append a pattern to the YAML file."""
            data, err = self._read_json_body()
            if err:
                return
            required = ("id", "intent", "regex", "type", "version")
            missing = [k for k in required if k not in data]
            if missing:
                _json_response(
                    self,
                    {"error": f"missing fields: {missing}"},
                    400,
                )
                return
            # Validate regex compiles
            try:
                re.compile(data["regex"])
            except re.error as exc:
                _json_response(self, {"error": f"bad regex: {exc}"}, 400)
                return
            entry = {
                "id": data["id"],
                "intent": data["intent"],
                "regex": data["regex"],
                "type": data["type"],
                "version": int(data["version"]),
            }
            try:
                _append_pattern_yaml(patterns_yaml_path, entry)
            except Exception as exc:
                _json_response(
                    self, {"error": f"yaml write failed: {exc}"}, 500
                )
                return
            _json_response(self, {"status": "ok", "pattern": entry}, 200)

    return Handler


def _mint_op_failed_alert(instance_name: str, op_id: str, db) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.upsert_pe_alert_state(
        alert_id=f"op_failed:{instance_name}:{op_id}",
        first_seen=now, last_seen=now, active=True,
    )


def _run_pe_retry_op(instance, job_id: str, op_id: str, db) -> None:
    from engine.providers import keychain_get
    token = keychain_get(instance.token_ref)
    try:
        req = urllib.request.Request(
            f"{instance.base_url}/api/jobs/{job_id}/retry",
            data=b"{}", method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            db.update_pe_op_log(op_id, state="ok", detail=None)
    except urllib.error.HTTPError as e:
        db.update_pe_op_log(op_id, state="failed", detail=f"http_{e.code}")
        _mint_op_failed_alert(instance.name, op_id, db)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        db.update_pe_op_log(op_id, state="failed", detail=str(e))
        _mint_op_failed_alert(instance.name, op_id, db)
    finally:
        db.release()


def _run_pe_kick_op(instance, op_id: str, db) -> None:
    import subprocess
    try:
        if instance.kick_method == "launchctl":
            uid = os.getuid()
            result = subprocess.run(
                ["launchctl", "kickstart", "-k", f"gui/{uid}/com.poster-worker"],
                capture_output=True, timeout=15,
            )
        else:  # ssh
            result = subprocess.run(
                ["ssh", "-o", "ConnectTimeout=5", instance.ssh_host,
                 "docker", "restart", "poster-worker"],
                capture_output=True, timeout=30,
            )
        if result.returncode == 0:
            db.update_pe_op_log(op_id, state="ok", detail=None)
        else:
            db.update_pe_op_log(op_id, state="failed", detail=result.stderr.decode()[:500])
            _mint_op_failed_alert(instance.name, op_id, db)
    except subprocess.TimeoutExpired:
        db.update_pe_op_log(op_id, state="failed", detail="timeout")
        _mint_op_failed_alert(instance.name, op_id, db)
    except Exception as e:  # noqa: BLE001 — surfacing any control failure into pe_op_log, not raising into a daemon thread
        db.update_pe_op_log(op_id, state="failed", detail=str(e))
        _mint_op_failed_alert(instance.name, op_id, db)
    finally:
        db.release()


def create_server(
    db: UsageDB,
    token_holder: TokenHolder,
    port: int = 17420,
    classification_path: Path | None = None,
    patterns_yaml_path: Path | None = None,
    pe_instances: list | None = None,
    host: str | None = None,
    watchdog: Watchdog | None = None,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to `host` with the given db and token holder.

    `host` defaults to $ENGINE_HOST, else the tailnet address — the engine is
    reachable from the tailnet, not from the LAN or loopback. Pass
    host="127.0.0.1" explicitly for local-only use (tests do).
    Use port=0 to let the OS pick a random available port (useful for tests).
    `classification_path` and `patterns_yaml_path` default to on-disk locations.
    """
    handler_class = _make_handler_class(
        db,
        token_holder,
        classification_path or _DEFAULT_CLASSIFICATION_PATH,
        patterns_yaml_path or _DEFAULT_PATTERNS_YAML_PATH,
        pe_instances=pe_instances,
        watchdog=watchdog,
    )
    bind_host = host or os.environ.get("ENGINE_HOST", "100.92.111.112")
    # Threading, not HTTPServer: a browser preconnect opens a socket and sends
    # nothing, and a single-threaded server blocks in readline() on it while every
    # real request waits — the Overview tab sat on "Loading…" (2026-09-27).
    # db is safe across threads: it opens one sqlite3 connection per thread.
    server = ThreadingHTTPServer((bind_host, port), handler_class)
    return server

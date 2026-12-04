"""Sessions tab backend (session revive, story 4).

Shells out to the governance ledger, `scripts/session_ledger.py` in 00_Governance,
for the rows and the pin verbs, and to `dagu enqueue session-revive` for a wake.
Spec: 00_Governance docs/superpowers/specs/2026-12-04-session-revive-design.md.

_run() is the single seam to those processes; the tests replace it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

GOV_ROOT = Path(os.environ.get("GOVERNANCE_ROOT", "~/projects/00_Governance")).expanduser()
PY = os.environ.get("GOVERNANCE_PY", "/Users/jcords-macmini/projects-local/00_Governance/.venv/bin/python")
LEDGER = GOV_ROOT / "scripts" / "session_ledger.py"
CACHE_TTL_S = 60
LIST_TIMEOUT_S = 60
# launchd starts the engine with a bare PATH; dagu lives in Homebrew.
EXTRA_PATH = "/opt/homebrew/bin:/usr/local/bin"
# Session ids are uuids; refuse anything an argv parser could read as an option.
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

_lock = threading.Lock()
_cache: dict = {"rows": None, "generated_at": None, "at": 0.0}


def _run(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    env = {**os.environ, "PATH": f"{EXTRA_PATH}:{os.environ.get('PATH', '')}"}
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, env=env)


def _call(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    """_run that turns a launch failure or timeout into a failed CompletedProcess."""
    try:
        return _run(args, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"timed out after {timeout}s")
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def _tail(text: str, n: int = 3) -> str:
    return "\n".join((text or "").strip().splitlines()[-n:])


def valid_session_id(session_id) -> bool:
    return isinstance(session_id, str) and bool(SESSION_ID_RE.match(session_id))


def invalidate() -> None:
    with _lock:
        _cache.update(rows=None, generated_at=None, at=0.0)


def fetch_rows(force: bool = False) -> dict:
    """{"rows", "generated_at", "stale"[, "error"]}; cached CACHE_TTL_S, last good rows on failure."""
    with _lock:
        fresh = _cache["rows"] is not None and time.monotonic() - _cache["at"] < CACHE_TTL_S
        if fresh and not force:
            return {"rows": _cache["rows"], "generated_at": _cache["generated_at"], "stale": False}
        done = _call([PY, str(LEDGER), "list", "--json"], timeout=LIST_TIMEOUT_S)
        rows, error = None, None
        if done.returncode == 0:
            try:
                rows = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
            except ValueError as exc:
                error = f"unparseable ledger output: {exc}"
        else:
            error = _tail(done.stderr) or f"session_ledger exit {done.returncode}"
        if rows is None:
            return {"rows": _cache["rows"] or [], "generated_at": _cache["generated_at"],
                    "stale": True, "error": error}
        _cache.update(rows=rows, at=time.monotonic(),
                      generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        return {"rows": rows, "generated_at": _cache["generated_at"], "stale": False}


def _verb(*args: str) -> dict:
    done = _call([PY, str(LEDGER), *args])
    invalidate()
    return {"ok": done.returncode == 0, "stderr": _tail(done.stderr)}


def pin(session_id: str, outcome_line: str) -> dict:
    # One argv token: a line starting with '-' must not read as an option.
    return _verb("pin", session_id, f"--outcome={outcome_line}")


def unpin(session_id: str) -> dict:
    return _verb("unpin", session_id)


def reached(session_id: str) -> dict:
    return _verb("reached", session_id)


def wake(session_id: str) -> dict:
    """Queue one forced wake on the session-revive DAG (dagu 2.28: params after `--`)."""
    done = _call(["dagu", "enqueue", "session-revive", "--", f"SESSION={session_id}"])
    invalidate()
    return {"ok": done.returncode == 0, "stderr": _tail(done.stderr)}

#!/bin/bash
# launcher.sh — Standalone engine launcher for launchd
# Reads OAuth token from Keychain, starts the Python engine.
# Waits while another process holds the engine port, then takes over.

set -uo pipefail

ENGINE_PORT="${ENGINE_PORT:-17420}"
ENGINE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_PREFIX="[engine-launcher]"
# Absolute path: launchd's PATH (/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin)
# has no /usr/sbin, so a bare `lsof` exited 127, the check read "port free",
# and every KeepAlive respawn died on EADDRINUSE (17k tracebacks by 2026-12-05).
LSOF=/usr/sbin/lsof
PORT_WAIT_SECONDS="${PORT_WAIT_SECONDS:-30}"

# Another engine holds the port (one started outside launchd, or by the menu-bar
# app). Exiting would make KeepAlive respawn this every ~10s, so wait instead:
# this job stays the supervisor and takes over when the other engine goes away.
if "$LSOF" -iTCP:"$ENGINE_PORT" -sTCP:LISTEN -P -n >/dev/null 2>&1; then
    echo "$LOG_PREFIX Port $ENGINE_PORT already in use, waiting for it to free"
    while "$LSOF" -iTCP:"$ENGINE_PORT" -sTCP:LISTEN -P -n >/dev/null 2>&1; do
        sleep "$PORT_WAIT_SECONDS"
    done
    echo "$LOG_PREFIX Port $ENGINE_PORT is free, starting"
fi

# Read OAuth token from Keychain
KEYCHAIN_JSON=$(security find-generic-password -s "Claude Code-credentials" -w 2>/dev/null)
if [[ -z "$KEYCHAIN_JSON" ]]; then
    echo "$LOG_PREFIX Cannot read Claude Code credentials from Keychain" >&2
    exit 1
fi

TOKEN=$(echo "$KEYCHAIN_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['claudeAiOauth']['accessToken'])" 2>/dev/null)
if [[ -z "$TOKEN" ]]; then
    echo "$LOG_PREFIX Cannot parse OAuth token from Keychain JSON" >&2
    exit 1
fi

echo "$LOG_PREFIX Starting engine on port $ENGINE_PORT"
cd "$ENGINE_DIR"
# Pass the token via the environment, not argv — process arguments are
# world-readable via `ps`, the environment of another user's process is not.
export CLAUDE_OAUTH_TOKEN="$TOKEN"
# Ensure token quota environment variables from launchd are exported to child
export TOKEN_BUDGET_QUOTA_7D="${TOKEN_BUDGET_QUOTA_7D:-1000000000}"
export TOKEN_BUDGET_QUOTA_5H="${TOKEN_BUDGET_QUOTA_5H:-50000000}"
echo "$LOG_PREFIX Quotas: 7D=$TOKEN_BUDGET_QUOTA_7D 5H=$TOKEN_BUDGET_QUOTA_5H" >&2
exec python3 -m engine.server --port "$ENGINE_PORT"

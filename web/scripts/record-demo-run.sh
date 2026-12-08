#!/usr/bin/env bash
# Record the 2:00 demo with up to three attempts.
#
# Each attempt:
#   1. restarts the API (kills any stuck server-side run),
#   2. clears the synthetic default tenant's chat/run rows (approvals stay),
#   3. records the real take into /tmp/opencode/demo-raw/take-N,
#   4. checks the marks for the three beats the demo must contain.
#
# The database was dumped to /tmp/opencode/msoe_db_before_demo.sql before any
# demo-state cleanup. This script never touches a real school.

set -u
cd "$(dirname "$0")/.." || exit 1

BASE=/tmp/opencode/demo-raw
API=http://127.0.0.1:8000
mkdir -p "$BASE"

reset_demo() {
  echo "[reset] restarting API to clear in-flight runs"
  podman restart msoe_api >/dev/null 2>&1 || true
  for _ in $(seq 1 90); do
    if curl -sf "$API/health" >/dev/null 2>&1; then break; fi
    sleep 1
  done
  podman exec -i msoe_postgres psql -U msoe_admin -d msoe_db -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
BEGIN;
DELETE FROM agent_run_events WHERE goal_id IN (SELECT goal_id FROM agent_goals WHERE school_id='default');
DELETE FROM agent_steps WHERE run_id IN (SELECT run_id FROM agent_runs WHERE school_id='default');
DELETE FROM chat_artifacts WHERE school_id='default';
DELETE FROM chat_thread_reads WHERE thread_id IN (SELECT thread_id FROM chat_threads WHERE school_id='default');
DELETE FROM chat_messages WHERE thread_id IN (SELECT thread_id FROM chat_threads WHERE school_id='default');
DELETE FROM agent_goals WHERE school_id='default';
DELETE FROM agent_runs WHERE school_id='default';
DELETE FROM chat_threads WHERE school_id='default';
COMMIT;
SQL
}

for attempt in 1 2 3 4 5; do
  echo
  echo "================ TAKE $attempt ================"
  reset_demo
  TAKE="$BASE/take-$attempt"
  rm -rf "$TAKE"
  mkdir -p "$TAKE"
  DEMO_OUT_DIR="$TAKE" node scripts/record-demo.cjs
  STATUS=$?

  OK=1
  [ "$STATUS" -ne 0 ] && OK=0
  [ -f "$TAKE/marks.json" ] || OK=0
  if [ "$OK" -eq 1 ]; then
    grep -q '"name": "end"' "$TAKE/marks.json" || OK=0
    grep -q '"name": "artifact_panel"' "$TAKE/marks.json" || OK=0
    grep -q '"code": "NO_EVIDENCE"' "$TAKE/marks.json" || OK=0
    grep -q '"code": "SEND_REQUIRES_APPROVAL"' "$TAKE/marks.json" || OK=0
  fi

  if [ "$OK" -eq 1 ]; then
    echo "TAKE_OK $TAKE"
    echo "$TAKE" > "$BASE/latest-take.txt"
    exit 0
  fi
  echo "TAKE_RETRY $attempt (status=$STATUS)"
done

echo "TAKE_FAILED"
exit 1

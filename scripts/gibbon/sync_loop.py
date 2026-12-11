#!/usr/bin/env python3
"""Unattended Gibbon → MSOE sync loop (Phase G5).

One process performs three jobs:

1. pull and ingest the SIS incrementally,
2. persist last success / error / counts / watermark / failure count,
3. retry failed outbox rows whose backoff is due.

A run that keeps failing backs off exponentially and then becomes an explicit
dead letter.  The loop keeps polling the dead-letter flag but does not hammer
the source; ``--reset-dead-letter`` clears it after an operator fix.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

# Work both as /app/sync_loop.py in the container and as
# scripts/gibbon/sync_loop.py from the repository.
_here = Path(__file__).resolve()
for _candidate in (_here.parent, _here.parents[2] if len(_here.parents) > 2 else _here.parent):
    if (_candidate / "gibbon_bridge.py").is_file():
        sys.path.insert(0, str(_candidate))
        break

CONNECTOR = "gibbon"


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_dead_letter(store: Any, school_id: str) -> Optional[dict[str, Any]]:
    raw = store.get(CONNECTOR, school_id, "sync.dead_letter") or ""
    if not raw:
        return None
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"detail": raw}
    except ValueError:
        return {"detail": raw}


def reset_dead_letter(store: Any, school_id: str) -> bool:
    store.put(CONNECTOR, school_id, "sync.dead_letter", "")
    store.put(CONNECTOR, school_id, "sync.failures", "0")
    return True


def _default_sync(school_id: str, full: bool) -> dict[str, Any]:
    import gibbon_bridge
    return gibbon_bridge.sync_all(school_id=school_id, full=full)


def retry_due_outbox(limit: int = 20) -> dict[str, Any]:
    """Retry FAILED outbox rows whose backoff has elapsed."""
    import main
    from action_outbox import is_outcome_uncertain

    rows = main.action_outbox_store.due_failed(limit=limit)
    results: list[dict[str, Any]] = []
    for row in rows:
        # Defense in depth (due_failed already excludes these): an
        # OUTCOME_UNCERTAIN row may already have reached its provider, so
        # automatic retry could double-send.  It waits for a human.
        if is_outcome_uncertain(row):
            results.append({"outbox_id": row["id"], "action_id": row["action_id"],
                            "skipped": "outcome uncertain; human reconciliation required"})
            continue
        record = main.approval_store.get(row["action_id"])
        if record is None:
            results.append({"outbox_id": row["id"], "action_id": row["action_id"],
                            "skipped": "action missing"})
            continue
        # RBAC A2: automatic retry is a third dispatch path.  It may only
        # replay an action that is already EXECUTED and whose recorded approver
        # held <domain>:approve.  Legacy rows without that provenance fail
        # closed and wait for a human re-approval.
        domain = main.rbac_domains.domain_for_record(record)
        approver_role = str(record.get("approved_by_role") or "")
        if (str(record.get("status")) != "EXECUTED" or not domain
                or not approver_role
                or not main.auth_gibbon.role_can_approve(
                    approver_role, domain)):
            results.append({"outbox_id": row["id"], "action_id": row["action_id"],
                            "skipped": "no domain approval provenance"})
            continue
        result = main._dispatch_side_effect(record, row["action_id"])
        results.append({
            "outbox_id": row["id"],
            "action_id": row["action_id"],
            "failed": bool(result.get("failed")),
            "error": result.get("error"),
        })
    return {"attempted": len(results), "results": results}


def run_once(
    school_id: str = "default",
    *,
    store: Any = None,
    sync_func: Optional[Callable[[], dict[str, Any]]] = None,
    outbox_retry_func: Optional[Callable[[], dict[str, Any]]] = None,
    full: bool = False,
    base_delay_s: int = 15,
    max_delay_s: int = 300,
    max_failures: int = 6,
) -> dict[str, Any]:
    """One cycle: skip dead letters, else sync and retry due outbox rows."""
    from connectors.state import default_store, record_sync_run

    store = store or default_store()
    dead = read_dead_letter(store, school_id)
    if dead is not None:
        try:
            outbox_result = (outbox_retry_func() if outbox_retry_func is not None
                             else retry_due_outbox())
        except Exception as exc:
            outbox_result = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        return {"status": "DEAD_LETTER", "skipped": True, "school_id": school_id,
                "last_error": dead.get("last_error"), "dead_letter": dead,
                "outbox": outbox_result}

    try:
        failures = int(store.get(CONNECTOR, school_id, "sync.failures") or "0")
    except ValueError:
        failures = 0

    outbox_result: dict[str, Any]
    try:
        summary = (sync_func() if sync_func is not None
                   else _default_sync(school_id, full))
        rows = dict(summary.get("rows_in_last_sync") or {})
        watermark = summary.get("watermark")
        record_sync_run(store, CONNECTOR, school_id, rows=rows,
                        watermark=str(watermark) if watermark is not None else None)
        store.put(CONNECTOR, school_id, "sync.failures", "0")
        store.put(CONNECTOR, school_id, "sync.dead_letter", "")
        status = "OK"
        error = None
    except Exception as exc:
        failures += 1
        error = f"{type(exc).__name__}: {exc}"[:300]
        record_sync_run(store, CONNECTOR, school_id, error=error)
        store.put(CONNECTOR, school_id, "sync.failures", str(failures))
        is_dead = failures >= max_failures
        retry_in = min(base_delay_s * (2 ** (failures - 1)), max_delay_s)
        if is_dead:
            payload = {"at": _now(), "attempts": failures, "last_error": error}
            store.put(CONNECTOR, school_id, "sync.dead_letter",
                      json.dumps(payload))
            status = "DEAD_LETTER"
        else:
            status = "FAILED"
        rows = {}

    try:
        outbox_result = (outbox_retry_func() if outbox_retry_func is not None
                         else retry_due_outbox())
    except Exception as exc:  # outbox trouble must not mask the sync result
        outbox_result = {"error": f"{type(exc).__name__}: {exc}"[:300]}

    result: dict[str, Any] = {
        "status": status,
        "school_id": school_id,
        "checked_at": _now(),
        "outbox": outbox_result,
    }
    if status == "OK":
        result.update({"rows_in_last_sync": rows, "watermark": watermark})
    else:
        result.update({
            "attempt": failures,
            "retry_in_s": retry_in,
            "last_error": error,
        })
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="MSOE/Gibbon operational sync loop")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--interval", type=int,
                        default=_env_int("MSOE_SYNC_INTERVAL_S", 300))
    parser.add_argument("--school-id", default=os.environ.get("MSOE_SCHOOL_ID", "default"))
    parser.add_argument("--full", action="store_true", help="force a full snapshot")
    parser.add_argument("--max-failures", type=int,
                        default=_env_int("MSOE_SYNC_MAX_FAILURES", 6))
    parser.add_argument("--base-delay", type=int,
                        default=_env_int("MSOE_SYNC_BASE_DELAY_S", 15))
    parser.add_argument("--max-delay", type=int,
                        default=_env_int("MSOE_SYNC_MAX_DELAY_S", 300))
    parser.add_argument("--no-outbox", action="store_true",
                        help="do not retry failed outbox rows")
    parser.add_argument("--reset-dead-letter", action="store_true")
    args = parser.parse_args(argv)

    from connectors.state import default_store

    store = default_store()
    if args.reset_dead_letter:
        reset_dead_letter(store, args.school_id)
        print(json.dumps({"status": "RESET", "school_id": args.school_id}))
        return 0

    outbox_func = None if args.no_outbox else retry_due_outbox
    while True:
        result = run_once(
            args.school_id, store=store, outbox_retry_func=outbox_func,
            full=args.full, base_delay_s=args.base_delay,
            max_delay_s=args.max_delay, max_failures=args.max_failures,
        )
        print(json.dumps(result), flush=True)
        if args.once:
            return 0 if result["status"] == "OK" else 2
        delay = result.get("retry_in_s") or args.interval
        try:
            time.sleep(max(1, delay))
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())

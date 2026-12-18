"""BT-PERF battle tests: ERP scale/pagination, API responsiveness, UI budgets.

Run with the bench up:  python3 -m bench.battle_perf
Prints one PASS/FAIL line per check and exits non-zero on any FAIL.
No secrets are printed; only timings, counts and sizes.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from bench.battle_client import authenticated_client
from bench.battle_erp import ALPHA, GROUP, get, page_all

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
ERP_BASE = os.environ.get("MSOE_SIM_ERP_URL", "http://127.0.0.1:8100").rstrip("/")
API_BASE = os.environ.get("MSOE_BENCH_API_URL", "http://127.0.0.1:8000").rstrip("/")
LAUNCHER_URL = os.environ.get("MSOE_BENCH_LAUNCHER_URL", "http://127.0.0.1:5199")
VITE_URL = os.environ.get("MSOE_BENCH_VITE_URL", "http://127.0.0.1:5173/enterprise-app.html")
RUNTIME = Path.home() / ".cache" / "alan-bench"

results: list[tuple[str, bool, str]] = []


def check(check_id: str, ok: bool, detail: str) -> None:
    results.append((check_id, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {check_id} {detail}")


def _timed(fn: Any) -> tuple[Any, float]:
    started = time.monotonic()
    value = fn()
    return value, time.monotonic() - started


def _rss_mb(pid: int) -> float | None:
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024.0
    return None


def _erp_pid() -> int | None:
    path = RUNTIME / "erp.pid"
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def perf_01() -> None:
    # Cursor walk over the full roster with a hard time bound.
    started = time.monotonic()
    students = page_all(GROUP, "students", limit=200)
    walk_seconds = time.monotonic() - started
    ids = [row["student_id"] for row in students]
    check(
        "BT-PERF-01a",
        len(ids) == 732 and len(set(ids)) == 732 and walk_seconds < 30.0,
        f"cursor walk students={len(ids)} unique={len(set(ids))} in {walk_seconds:.2f}s (limit=200)",
    )

    # Cursor pages stay bounded: each page respects limit.
    page = get(GROUP, "/api/v1/students", limit=50).json()
    check(
        "BT-PERF-01b",
        page["count"] == 50
        and len(page["items"]) == 50
        and page["total"] == 732
        and bool(page.get("next_cursor")),
        f"limit=50 count={page['count']} total={page['total']} next={bool(page.get('next_cursor'))}",
    )

    # Attendance date/session filters stay bounded and filtered server-side.
    sample = page_all(GROUP, "attendance", limit=200)
    sample_row = sample[0]
    date_value = str(sample_row.get("session_date") or "")[:10]
    student_id = sample_row["student_id"]
    by_date, date_seconds = _timed(
        lambda: get(GROUP, "/api/v1/attendance", date=date_value, limit=50)
    )
    by_date_body = by_date.json()
    date_rows = by_date_body.get("items", [])
    check(
        "BT-PERF-01c",
        by_date.status_code == 200
        and len(date_rows) <= 50
        and by_date_body.get("count") == len(date_rows)
        and all(str(row.get("session_date", ""))[:10] == date_value for row in date_rows)
        and date_seconds < 10.0,
        f"date={date_value} rows={len(date_rows)} total={by_date_body.get('total')} "
        f"in {date_seconds:.2f}s",
    )
    by_student = get(GROUP, "/api/v1/attendance", student_id=student_id, limit=25).json()
    check(
        "BT-PERF-01d",
        len(by_student.get("items", [])) <= 25
        and all(row["student_id"] == student_id for row in by_student.get("items", [])),
        f"student filter rows={len(by_student.get('items', []))} total={by_student.get('total')}",
    )

    # No unbounded response: tiny limit produces a tiny payload.
    tiny = get(GROUP, "/api/v1/attendance", limit=1)
    check(
        "BT-PERF-01e",
        tiny.status_code == 200
        and len(tiny.json().get("items", [])) == 1
        and len(tiny.content) < 20_000,
        f"limit=1 items={len(tiny.json().get('items', []))} bytes={len(tiny.content)}",
    )

    # Server memory stays sane across the whole walk.
    pid = _erp_pid()
    rss = _rss_mb(pid) if pid else None
    check(
        "BT-PERF-01f",
        pid is not None and rss is not None and rss < 1024.0,
        f"erp pid_present={pid is not None} rss_mb={None if rss is None else round(rss, 1)} cap_mb=1024",
    )


def _api_latency(
    client: httpx.Client, path: str, *, budget: float, code: str, label: str
) -> float:
    response, seconds = _timed(lambda: client.get(path))
    ok = response.status_code == 200 and seconds < budget
    check(code, ok, f"{label} {path} status={response.status_code} in {seconds:.3f}s budget={budget}s")
    return seconds


def perf_02() -> None:
    with httpx.Client(base_url=API_BASE, timeout=30.0) as anon:
        _api_latency(anon, "/health", budget=2.0, code="BT-PERF-02a", label="health")
        _api_latency(anon, "/ready", budget=2.0, code="BT-PERF-02b", label="ready")
        _api_latency(anon, "/api/enterprise/v1/meta", budget=5.0, code="BT-PERF-02c", label="meta")
        launcher, launcher_seconds = _timed(lambda: anon.get(f"{LAUNCHER_URL}/"))
        check(
            "BT-PERF-02d",
            launcher.status_code == 200 and launcher_seconds < 3.0,
            f"launcher status={launcher.status_code} in {launcher_seconds:.3f}s budget=3s",
        )
        vite, vite_seconds = _timed(lambda: anon.get(VITE_URL))
        check(
            "BT-PERF-02e",
            vite.status_code == 200 and vite_seconds < 5.0,
            f"vite shell status={vite.status_code} in {vite_seconds:.3f}s budget=5s",
        )

    client = authenticated_client()
    try:
        _api_latency(client, "/api/enterprise/v1/today", budget=5.0, code="BT-PERF-02f", label="today")
        _api_latency(client, "/api/enterprise/v1/threads", budget=5.0, code="BT-PERF-02g", label="threads")
    finally:
        client.close()

    # Bundle budget is a hard release gate.
    try:
        budget_run = subprocess.run(
            ["node", "scripts/qa_bundle_budget.mjs"],
            cwd=WEB,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        budget_body = json.loads(budget_run.stdout or "{}")
        check(
            "BT-PERF-02h",
            budget_run.returncode == 0 and budget_body.get("status") == "ok",
            f"bundle budget status={budget_body.get('status')} "
            f"js={budget_body.get('jsGzipTotalBytes')} css={budget_body.get('cssGzipTotalBytes')} "
            f"largest={budget_body.get('largestJs', {}).get('gzip')}",
        )
    except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
        check("BT-PERF-02h", False, f"bundle budget error {type(exc).__name__}")

    # Design-target capacity simulation (deterministic planning check).
    from alan_platform.resilience import DESIGN_TARGETS, LoadTestSample, run_load_test

    report = run_load_test(
        DESIGN_TARGETS,
        LoadTestSample(
            simple_latencies_seconds=(2.0, 4.0, 8.0, 11.0, 14.0),
            deep_investigation_latencies_seconds=(40.0, 60.0, 90.0, 110.0, 118.0),
            students=800,
            staff=90,
            documents=40_000,
            events_per_day=20_000,
            worker_events_per_second=5.0,
            failed_requests=1,
            total_requests=10_000,
        ),
    )
    check(
        "BT-PERF-02i",
        report["simulated"] is True and report["passed"] is True,
        f"load simulation passed={report['passed']} blockers={report['blockers']} "
        f"metrics={json.dumps(report['metrics'], sort_keys=True)}",
    )

    # Production UI e2e suite completes within its own timeout.
    started = time.monotonic()
    try:
        playwright = subprocess.run(
            ["npx", "playwright", "test"],
            cwd=WEB,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        elapsed = time.monotonic() - started
        tail = (playwright.stdout or "").strip().splitlines()[-1:] or [""]
        check(
            "BT-PERF-02j",
            playwright.returncode == 0 and "passed" in tail[0] and elapsed < 300.0,
            f"playwright exit={playwright.returncode} in {elapsed:.1f}s result={tail[0][:80]}",
        )
    except subprocess.SubprocessError as exc:
        check("BT-PERF-02j", False, f"playwright error {type(exc).__name__}")


def main() -> int:
    for fn in (perf_01, perf_02):
        try:
            fn()
        except Exception as exc:  # battle harness: record, do not abort the matrix
            check(f"{fn.__name__.upper().replace('_', '-')}-EXCEPTION", False, f"{type(exc).__name__}: {exc}")
    failures = [row for row in results if not row[1]]
    print(f"\nSUMMARY checks={len(results)} pass={len(results) - len(failures)} fail={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

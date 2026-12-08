"""Trace connections must survive a database restart.

The judge demo hit this on Fly: Postgres restarted mid-run, the thread-local
trace connection was left in place, and every retry committed on the dead
socket. Recovery has to discard the connection so the next call reconnects.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("psycopg2")


def _trace():
    try:
        from agent import trace
    except Exception as exc:  # pragma: no cover - environment failure
        if os.environ.get("MSOE_ALAN_REQUIRE_PG") == "1":
            pytest.fail(f"PostgreSQL is required for this gate but unavailable: {exc}")
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    return trace


def test_a_closed_connection_is_replaced():
    trace = _trace()
    old = trace._connect()
    old.close()

    fresh = trace._connect()

    assert fresh is not old
    assert fresh.closed == 0
    trace.close_thread_connection()


def test_release_on_a_dead_connection_does_not_raise_and_resets():
    trace = _trace()
    conn = trace._connect()
    conn.close()

    trace._release(conn)  # must not raise InterfaceError

    assert getattr(trace._TRACE_LOCAL, "conn", None) is None
    replacement = trace._connect()
    assert replacement.closed == 0
    trace.close_thread_connection()

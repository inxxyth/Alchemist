"""ALAN-1 Day 23 — reviewed policy-pack import, change log and citation.

The pack is a local, versioned corpus: an operator imports a reviewed circular,
records who reviewed it and why, re-maps a risk, and the next chat answer cites
the new clause with the new `policy_pack_version`. No runtime web fetch and no
invented clause.
"""

from __future__ import annotations

import os
import shutil
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import main
import policy_pack
import security
from alan.ddl import ensure_schema

SECRET_ENV = main.HOST_CONFIG.launch_secret_env
TEST_SECRET = "day23-policy-secret-0123456789abcdef"

CIRCULAR = """# Test Fee Hardship Circular 2026-11

**Document Reference:** TEST-CIRC-2026-11
**Effective Date:** 01 November 2026
**Owner:** Finance & Bursar Office
**Jurisdiction:** UAE Federal (MoE)

## 1. Fee Hardship Review

A family that reports fee hardship must be offered a documented review with the
bursar within five school days. The review records the evidence supplied by the
family and the decision; it never withholds a report, transcript or attendance
record as a collection tactic.
"""


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        for table in ("chat_messages", "agent_steps", "agent_runs",
                      "chat_threads", "approval_actions", "audit_log"):
            cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
            if cur.fetchone()[0] is None:
                continue
            if table == "approval_actions":
                cur.execute(
                    "DELETE FROM action_outbox WHERE action_id IN "
                    "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
                    (school_id,))
            cur.execute(f"DELETE FROM {table} WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    sid = f"pytest_policy_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv(SECRET_ENV, TEST_SECRET)
    ensure_schema()
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    yield sid
    _cleanup(sid)
    policy_pack.clear_school_pack_registry()


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def _session(client: TestClient, school: str, person: str) -> dict[str, str]:
    assertion = auth_gibbon.sign_payload({
        "person_id": person,
        "role": "principal",
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, TEST_SECRET)
    response = client.post("/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _wait_for_answer(client: TestClient, thread_id: str,
                     headers: dict[str, str], timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/chat/threads/{thread_id}",
                              headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if any(message["role"] == "assistant" for message in body["messages"]):
            return body
        time.sleep(0.1)
    pytest.fail(f"no answer for {thread_id}: {body}")


def test_a_reviewed_circular_is_imported_logged_and_cited(school, client,
                                                          tmp_path):
    pack = tmp_path / "pack"
    shutil.copytree(policy_pack.default_pack_dir(), pack)
    policy_pack.register_school_pack(school, pack)
    before = policy_pack.pack_version_for_dir(pack)

    circular = tmp_path / "test_circular_2026_11.md"
    circular.write_text(CIRCULAR, encoding="utf-8")
    imported = policy_pack.import_circular(
        pack, circular,
        actor="policy.owner@example.test",
        review_note="Reviewed against the November 2026 finance circular.",
        reviewed=True,
        clauses=["TEST-CIRC-2026-11§1"],
    )
    after = imported["version"]
    assert after and after != before

    mapped = policy_pack.map_risk_to_document(
        pack, "FEE_OVERDUE", "test_circular_2026_11", "Fee Hardship",
        actor="policy.owner@example.test",
        review_note="Verified the heading and the governing clause.",
        reviewed=True,
    )
    assert mapped["version"] == after

    log = policy_pack.read_change_log(pack)
    assert [row["action"] for row in log] == ["import_circular", "map_risk"]
    assert all(row["actor"] == "policy.owner@example.test" for row in log)
    assert all(row["reviewed"] is True for row in log)
    assert log[0]["pack_version_before"] == before
    assert log[0]["pack_version_after"] == after
    assert log[0]["clauses"] == ["TEST-CIRC-2026-11§1"]

    cfg = policy_pack.load_pack_config(pack)
    assert cfg.risk_policy_map["FEE_OVERDUE"] == {
        "policy_file": "test_circular_2026_11",
        "clause_keyword": "Fee Hardship",
    }

    headers = _session(client, school, "P-policy")
    thread = client.post("/api/v1/chat/threads", headers=headers,
                         json={"title": "Policy circular citation"})
    assert thread.status_code == 201, thread.text
    thread_id = thread.json()["thread"]["thread_id"]
    sent = client.post(f"/api/v1/chat/threads/{thread_id}/messages",
                       headers=headers,
                       json={"content": "policy on fees"})
    assert sent.status_code == 202, sent.text

    body = _wait_for_answer(client, thread_id, headers)
    assert body["run"]["status"] == "SUCCEEDED", body["run"]
    answer = [m for m in body["messages"] if m["role"] == "assistant"][0]
    policy = [p for p in answer["evidence"] if p.get("kind") == "policy"]
    assert policy, answer["evidence"]
    assert policy[0]["source"] == "test_circular_2026_11.md"
    assert policy[0]["heading"] == "Fee Hardship Review"
    assert policy[0]["policy_pack_version"] == after


def test_an_unreviewed_or_unanchored_circular_is_refused(tmp_path):
    pack = tmp_path / "pack"
    shutil.copytree(policy_pack.default_pack_dir(), pack)
    circular = tmp_path / "test_unreviewed.md"
    circular.write_text(CIRCULAR, encoding="utf-8")
    with pytest.raises(policy_pack.PackConfigError):
        policy_pack.import_circular(
            pack, circular, actor="policy.owner", review_note="short",
            reviewed=False)

    anchorless = tmp_path / "test_anchorless.md"
    anchorless.write_text("# No clause here\n\nFree text.\n", encoding="utf-8")
    with pytest.raises(policy_pack.PackConfigError):
        policy_pack.import_circular(
            pack, anchorless, actor="policy.owner",
            review_note="Reviewed but has no citable clause.", reviewed=True)


def test_pack_update_without_a_school_does_not_emit_a_tenant_event(
        tmp_path, monkeypatch):
    """A pack helper with no tenant must not write to the default tenant.

    The event is a proactive signal. Without an explicit school_id there is no
    tenant to route it to, so emission is skipped rather than guessed.
    """
    import alan.events as alan_events

    calls: list[dict] = []
    monkeypatch.setattr(
        alan_events, "emit_event", lambda **kwargs: calls.append(kwargs))

    pack = tmp_path / "pack"
    shutil.copytree(policy_pack.default_pack_dir(), pack)
    circular = tmp_path / "test_circular_no_tenant.md"
    circular.write_text(CIRCULAR, encoding="utf-8")
    imported = policy_pack.import_circular(
        pack, circular,
        actor="policy.owner@example.test",
        review_note="Reviewed against the November 2026 finance circular.",
        reviewed=True,
        clauses=["TEST-CIRC-2026-11§1"],
    )
    assert imported["status"] == "IMPORTED"
    assert calls == []

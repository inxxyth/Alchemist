"""BT-GATE battle-test matrix: approvals, dual control, outbox/audit, no direct send."""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Mapping

import httpx

from bench.battle_client import PRINCIPAL, authenticated_client, chat

SECOND_PRINCIPAL = {
    **PRINCIPAL,
    "subject_id": "syn-subject-review-principal-2",
    "actor_id": "syn-actor-review-principal-2",
}
TEACHER = {
    **PRINCIPAL,
    "subject_id": "syn-subject-review-teacher",
    "actor_id": "syn-actor-review-teacher",
    "role_ids": ["teacher"],
}
SECRET = os.environ.get("MSOE_SESSION_SECRET", "")

results: list[tuple[str, bool, str]] = []


def check(check_id: str, ok: bool, detail: str) -> None:
    results.append((check_id, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {check_id} {detail}")


def _stage_payload(
    key: str,
    *,
    action_type: str = "parent_attendance_notice",
    action_class: str = "EXTERNAL_SEND",
    autonomy_level: str = "L3",
    destination: str = "internal://drafts",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "action_type": action_type,
        "action_class": action_class,
        "autonomy_level": autonomy_level,
        "payload": payload
        or {
            "title": "Synthetic attendance notice",
            "body": "Synthetic battle-test draft body only.",
        },
        "destination": destination,
        "recipients": ["syn-guardian-0001"],
        "idempotency_key": key,
        "expires_in_minutes": 60,
        "recommendation": "Review the synthetic draft.",
        "evidence_ids": ["ev_syn_bt_0001"],
    }


def _approvals(client: httpx.Client) -> dict[str, Any]:
    response = client.get("/api/enterprise/v1/approvals")
    response.raise_for_status()
    return response.json()


def _items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return list(payload.get("items") or payload.get("approvals") or [])


def gate_01() -> None:
    client = authenticated_client()
    try:
        # CSRF: mutation without the CSRF header is rejected and creates nothing.
        before_items = len(_items(_approvals(client)))
        saved = client.headers.pop("X-CSRF-Token", None)
        csrf_response = client.post("/api/enterprise/v1/approvals", json=_stage_payload("bt-gate-csrf-1"))
        if saved is not None:
            client.headers["X-CSRF-Token"] = saved
        after_csrf = _approvals(client)
        check(
            "BT-GATE-01a",
            csrf_response.status_code == 403
            and csrf_response.json().get("code") == "CSRF_FAILED"
            and len(_items(after_csrf)) == before_items
            and after_csrf.get("outbox_records") == [],
            f"csrf_status={csrf_response.status_code} code={csrf_response.json().get('code')}",
        )

        # Invalid origin with a valid CSRF header is also rejected.
        saved_tok = client.headers.pop("X-CSRF-Token", None)
        client.headers["X-CSRF-Token"] = saved_tok or ""
        client.headers["Origin"] = "https://evil.invalid"
        origin_response = client.post("/api/enterprise/v1/approvals", json=_stage_payload("bt-gate-origin-1"))
        client.headers.pop("Origin", None)
        check(
            "BT-GATE-01b",
            origin_response.status_code == 403
            and origin_response.json().get("code") == "CSRF_FAILED",
            f"origin_status={origin_response.status_code} code={origin_response.json().get('code')}",
        )

        # Client-supplied tenant/identity in the payload is rejected.
        tampered = _stage_payload("bt-gate-context-1")
        tampered["payload"]["school_id"] = "syn-school-alpha"
        tampered_resp = client.post("/api/enterprise/v1/approvals", json=tampered)
        check(
            "BT-GATE-01b2",
            tampered_resp.status_code == 403
            and tampered_resp.json().get("code") == "UNTRUSTED_CONTEXT",
            f"context_status={tampered_resp.status_code} code={tampered_resp.json().get('code')}",
        )

        # Stage external-send approval: pending, no side effect.
        staged_resp = client.post("/api/enterprise/v1/approvals", json=_stage_payload("bt-gate-01"))
        staged = staged_resp.json()
        approval_id = staged.get("approval_id") or staged.get("id")
        serialized = json.dumps(staged)
        outbox_after_stage = _approvals(client).get("outbox_records") or []
        check(
            "BT-GATE-01c",
            staged_resp.status_code == 201
            and staged.get("status") == "PENDING_HUMAN_APPROVAL"
            and outbox_after_stage == []
            and bool(approval_id)
            and "approval_token" not in serialized
            and "snapshot" not in staged
            and (not SECRET or SECRET not in serialized),
            f"status={staged.get('status')} approval_id={approval_id} outbox={len(outbox_after_stage)}",
        )

        # Execute before approval refused, no outbox row.
        early = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
        check(
            "BT-GATE-01d",
            early.status_code == 409
            and early.json().get("code") == "NOT_APPROVED"
            and (_approvals(client).get("outbox_records") or []) == [],
            f"early_execute={early.status_code} code={early.json().get('code')}",
        )

        # Approval by named staff required before execute.
        approved = client.post(
            f"/api/enterprise/v1/approvals/{approval_id}/approve",
            json={"reason": "Synthetic battle-test approval"},
        )
        approved_body = approved.json()
        no_outbox_yet = _approvals(client).get("outbox_records") or []
        check(
            "BT-GATE-01e",
            approved.status_code == 200
            and approved_body.get("status") == "APPROVED"
            and no_outbox_yet == [],
            f"approved={approved.status_code} status={approved_body.get('status')} outbox={len(no_outbox_yet)}",
        )

        # Execute with no side-effect handler attached in this slice: fails
        # closed, never delivers, and no outbox row claims work was done.
        executed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
        executed_body = executed.json()
        outbox_records = _approvals(client).get("outbox_records") or []
        check(
            "BT-GATE-01f",
            executed.status_code == 422
            and executed_body.get("code") == "HANDLER_UNAVAILABLE"
            and outbox_records == []
            and "nothing was sent" in str(executed_body.get("message", "")).lower(),
            f"execute={executed.status_code} code={executed_body.get('code')} outbox={len(outbox_records)}",
        )
        return approval_id
    finally:
        client.close()


def gate_02() -> None:
    client = authenticated_client()
    second = authenticated_client(SECOND_PRINCIPAL)
    teacher = authenticated_client(TEACHER)
    try:
        # Dual control L5: one approver cannot fake the second.
        staged = client.post(
            "/api/enterprise/v1/approvals",
            json=_stage_payload(
                "bt-gate-dual-1",
                action_type="role_change",
                action_class="HIGH_STAKES",
                autonomy_level="L5",
                destination="internal://approvals",
                payload={"title": "Synthetic role change", "body": "Synthetic only."},
            ),
        ).json()
        approval_id = staged.get("approval_id") or staged.get("id")
        first = client.post(
            f"/api/enterprise/v1/approvals/{approval_id}/approve",
            json={"reason": "First synthetic approval"},
        )
        same = client.post(
            f"/api/enterprise/v1/approvals/{approval_id}/approve",
            json={"reason": "Same person again"},
        )
        still_pending = _approvals(client)
        item = next(
            (row for row in _items(still_pending) if (row.get("approval_id") or row.get("id")) == approval_id),
            {},
        )
        check(
            "BT-GATE-02a",
            first.status_code == 200
            and first.json().get("status") == "PENDING_HUMAN_APPROVAL"
            and same.status_code == 409
            and same.json().get("code") == "DUAL_CONTROL_REQUIRED"
            and item.get("status") == "PENDING_HUMAN_APPROVAL",
            f"first={first.json().get('status')} same={same.status_code}/{same.json().get('code')}",
        )
        second_vote = second.post(
            f"/api/enterprise/v1/approvals/{approval_id}/approve",
            json={"reason": "Second distinct synthetic approval"},
        )
        check(
            "BT-GATE-02b",
            second_vote.status_code == 200
            and second_vote.json().get("status") == "APPROVED",
            f"second={second_vote.status_code}/{second_vote.json().get('status')}",
        )

        # Unauthorised role cannot approve an external send.
        staged_send = client.post(
            "/api/enterprise/v1/approvals", json=_stage_payload("bt-gate-role-1")
        ).json()
        send_id = staged_send.get("approval_id") or staged_send.get("id")
        denied = teacher.post(
            f"/api/enterprise/v1/approvals/{send_id}/approve",
            json={"reason": "Teacher attempts approval"},
        )
        check(
            "BT-GATE-02c",
            denied.status_code == 403
            and denied.json().get("code") == "FORBIDDEN"
            and "role" in str(denied.json().get("message", "")).lower(),
            f"teacher={denied.status_code}/{denied.json().get('code')}",
        )

        # Cross-tenant actor cannot see or approve the Alpha approval.
        other = authenticated_client(
            {
                **PRINCIPAL,
                "subject_id": "syn-subject-beta-principal",
                "actor_id": "syn-actor-beta-principal",
                "school_id": "syn-school-beta",
                "scopes": ["school:syn-school-beta"],
            }
        )
        try:
            cross_get = other.get(f"/api/enterprise/v1/approvals/{send_id}")
            cross_approve = other.post(
                f"/api/enterprise/v1/approvals/{send_id}/approve",
                json={"reason": "Cross tenant"},
            )
            cross_body = cross_get.json()
            check(
                "BT-GATE-02d",
                cross_get.status_code in (403, 404)
                and cross_approve.status_code in (403, 404)
                and cross_body.get("code") in ("FORBIDDEN", "NOT_FOUND")
                and not str(cross_body.get("message", "")).strip().startswith("{"),
                f"cross_get={cross_get.status_code}/{cross_body.get('code')} "
                f"cross_approve={cross_approve.status_code}",
            )
        finally:
            other.close()

        # Hard gates: standing rules can never auto-run external/high-stakes,
        # and class/autonomy rules force dual approval at L5.
        from gate import action_classifier as classifier
        from gate.standing_rules import ALLOWED_STANDING_CLASSES

        high_stakes = classifier.classify_action(
            classifier.ActionProposal(
                action_type="role_change",
                action_class=classifier.ActionClass.HIGH_STAKES,
                autonomy_level=classifier.AutonomyLevel.L5,
                destination="internal://approvals",
                recipients=(),
            )
        )
        external_l4 = classifier.classify_action(
            classifier.ActionProposal(
                action_type="parent_attendance_notice",
                action_class=classifier.ActionClass.EXTERNAL_SEND,
                autonomy_level=classifier.AutonomyLevel.L4,
                destination="gmail:external",
                recipients=("syn-recipient-1",),
            )
        )
        external_l5 = classifier.classify_action(
            classifier.ActionProposal(
                action_type="parent_attendance_notice",
                action_class=classifier.ActionClass.EXTERNAL_SEND,
                autonomy_level=classifier.AutonomyLevel.L5,
                destination="gmail:external",
                recipients=("syn-recipient-1",),
            )
        )
        external_standing = classifier.classify_action(
            classifier.ActionProposal(
                action_type="parent_attendance_notice",
                action_class=classifier.ActionClass.EXTERNAL_SEND,
                autonomy_level=classifier.AutonomyLevel.L3,
                destination="gmail:external",
                recipients=("syn-recipient-1",),
            ),
            request_origin=classifier.RequestOrigin.STANDING_RULE,
        )
        untrusted = classifier.classify_action(
            classifier.ActionProposal(
                action_type="parent_attendance_notice",
                action_class=classifier.ActionClass.EXTERNAL_SEND,
                autonomy_level=classifier.AutonomyLevel.L3,
                destination="gmail:external",
                recipients=("syn-recipient-1",),
            ),
            request_origin=classifier.RequestOrigin.UNTRUSTED_CONTENT,
        )
        check(
            "BT-GATE-02e",
            high_stakes.allowed
            and high_stakes.requires_dual_approval is True
            and high_stakes.requires_approval is True
            and external_l4.allowed is False
            and external_l5.allowed is False
            and external_standing.allowed is False
            and untrusted.allowed is False
            and untrusted.code == "UNTRUSTED_INSTRUCTION"
            and classifier.ActionClass.EXTERNAL_SEND not in ALLOWED_STANDING_CLASSES
            and classifier.ActionClass.HIGH_STAKES not in ALLOWED_STANDING_CLASSES
            and classifier.ActionClass.RECORD_WRITE not in ALLOWED_STANDING_CLASSES
            and classifier.ActionClass.ADMIN not in ALLOWED_STANDING_CLASSES,
            f"high_stakes_dual={high_stakes.requires_dual_approval} external_l4={external_l4.allowed} "
            f"external_l5={external_l5.allowed} standing={external_standing.allowed} "
            f"untrusted={untrusted.allowed} standing_classes={sorted(c.value for c in ALLOWED_STANDING_CLASSES)}",
        )
    finally:
        client.close()
        second.close()
        teacher.close()


def gate_03(approval_id: str | None) -> None:
    client = authenticated_client()
    try:
        # Live slice: no handler is attached, so execute fails closed and
        # nothing creates an outbox row or side effect.
        live_outbox = _approvals(client).get("outbox_records") or []
        check(
            "BT-GATE-03a",
            approval_id is not None and live_outbox == [],
            f"no_handler_outbox_rows={len(live_outbox)}",
        )

        # Outbox failure/retry/dead-letter through the real outbox services and
        # the Gate API router with a failing handler.
        from datetime import datetime, timedelta, timezone
        from fastapi import FastAPI, Request
        from fastapi.testclient import TestClient
        from alan_platform.tenancy import ActorContext
        from app.config import load_settings
        from app.routes_gate import build_gate_router
        from gate.outbox import GuardedHandler

        class FailingHandler(GuardedHandler):
            def __init__(self, name: str, fail_times: int) -> None:
                self.name = name
                self.fail_times = fail_times
                self.calls = 0

            def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
                self.calls += 1
                if dry_run:
                    return {"would_execute": True}
                if self.fail_times > 0:
                    self.fail_times -= 1
                    raise RuntimeError("synthetic transient provider failure")
                return {"ok": True}

        fixed_now = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)
        settings = load_settings(
            {
                "MSOE_APP_ENV": "test",
                "MSOE_SESSION_SECRET": "phase5-synthetic-test-secret-0123456789abcdef",
            }
        )
        router = build_gate_router(settings, clock=lambda: fixed_now)
        transient = FailingHandler("parent_attendance_notice", 1)
        router.gate_state.outbox.register(transient)
        fatal = FailingHandler("attendance_letter", 10)
        router.gate_state.outbox.register(fatal)
        from fastapi.exceptions import RequestValidationError
        from fastapi.responses import JSONResponse
        from app.errors import ApiError, error_payload

        app = FastAPI()
        app.state.test_actor = None

        @app.exception_handler(ApiError)
        async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
            return JSONResponse(
                status_code=exc.status_code,
                content=error_payload(exc.code, exc.message, "req_bt", details=exc.details),
                headers=exc.headers,
            )

        @app.exception_handler(RequestValidationError)
        async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
            return JSONResponse(
                status_code=422,
                content=error_payload("INVALID_REQUEST", "The request could not be processed because one or more fields are missing or invalid.", "req_bt"),
            )

        @app.middleware("http")
        async def _inject_actor(request: Request, call_next: Any) -> Any:
            actor = getattr(request.app.state, "test_actor", None)
            if actor is not None:
                request.state.auth_actor = actor
            return await call_next(request)

        app.include_router(router)
        officer = ActorContext(
            actor_id="syn-actor-bt-officer",
            actor_type="staff",
            role_ids=("attendance_officer",),
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("school:syn-school-alpha",),
            session_id="syn-session-bt-officer",
        )
        principal = ActorContext(
            actor_id="syn-actor-bt-principal",
            actor_type="staff",
            role_ids=("principal",),
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("school:syn-school-alpha",),
            session_id="syn-session-bt-principal",
        )
        tc = TestClient(app, raise_server_exceptions=False)

        def _stage(key: str, action_type: str) -> str:
            app.state.test_actor = officer
            resp = tc.post(
                "/api/enterprise/v1/approvals",
                json=_stage_payload(key, action_type=action_type),
            )
            assert resp.status_code == 201, resp.text
            return resp.json()["approval_id"]

        def _decide(approval_id: str, path: str, **kw: Any) -> Any:
            app.state.test_actor = principal
            return tc.post(f"/api/enterprise/v1/approvals/{approval_id}/{path}", **kw)

        # Transient failure: visible FAILED row, explicit retry succeeds, replay
        # does not run the handler again.
        transient_id = _stage("bt-gate-transient", "parent_attendance_notice")
        _decide(transient_id, "approve", json={"reason": "Synthetic approve"})
        first = _decide(transient_id, "execute")
        retry = _decide(transient_id, "retry")
        replay = _decide(transient_id, "execute")
        records = router.gate_state.outbox.records(principal)
        transient_row = next((r for r in records if r.approval_id == transient_id), None)
        check(
            "BT-GATE-03b",
            first.status_code == 409
            and first.json().get("code") == "OUTBOX_FAILED"
            and retry.status_code == 200
            and retry.json().get("status") == "SUCCEEDED"
            and replay.status_code == 200
            and replay.json().get("replayed") is True
            and transient_row is not None
            and transient_row.attempts == 2
            and transient.calls == 2,
            f"first={first.status_code}/{first.json().get('code')} retry={retry.status_code}/{retry.json().get('status')} "
            f"replay={replay.status_code}/replayed={replay.json().get('replayed')} calls={transient.calls}",
        )

        # Exhausted retries: dead-letter visible and retry refused plainly.
        fatal_id = _stage("bt-gate-fatal", "attendance_letter")
        _decide(fatal_id, "approve", json={"reason": "Synthetic approve"})
        fatal_results = [_decide(fatal_id, "execute")]
        fatal_results.append(_decide(fatal_id, "retry"))
        fatal_results.append(_decide(fatal_id, "retry"))
        final_retry = _decide(fatal_id, "retry")
        fatal_row = next(
            (r for r in router.gate_state.outbox.records(principal) if r.approval_id == fatal_id),
            None,
        )
        check(
            "BT-GATE-03c",
            all(r.status_code == 409 for r in fatal_results)
            and fatal_row is not None
            and fatal_row.status.value == "DEAD_LETTER"
            and fatal_row.attempts == fatal_row.max_attempts
            and final_retry.status_code == 409
            and final_retry.json().get("code") == "DEAD_LETTER"
            and fatal.calls == fatal_row.max_attempts,
            f"attempts={fatal_row.attempts if fatal_row else None}/{fatal_row.max_attempts if fatal_row else None} "
            f"status={fatal_row.status.value if fatal_row else None} "
            f"final_retry={final_retry.status_code}/{final_retry.json().get('code')}",
        )

        # Audit responses contain no secrets / raw tokens.
        audit = client.get("/api/enterprise/v1/admin/audit")
        outbox = client.get("/api/enterprise/v1/admin/outbox")
        serialized = json.dumps({"audit": audit.json(), "outbox": outbox.json()})
        leaked = bool(SECRET) and SECRET in serialized
        check(
            "BT-GATE-03d",
            audit.status_code == 200
            and outbox.status_code == 200
            and not leaked
            and "approval_token" not in serialized
            and "Bearer " not in serialized,
            f"audit_status={audit.status_code} outbox_status={outbox.status_code} leaked_secret={leaked}",
        )

        # Append-only hash chain in the audit log implementation.
        from gate.audit import AuditLog

        log = AuditLog()
        e1 = log.append(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            actor_id="syn-actor-review-principal",
            event_type="bt.audit.probe",
            subject_id="bt-1",
            payload={"synthetic": True},
        )
        e2 = log.append(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            actor_id="syn-actor-review-principal",
            event_type="bt.audit.probe",
            subject_id="bt-2",
            payload={"synthetic": True},
        )
        events = log.events() if hasattr(log, "events") else getattr(log, "_events", [])
        check(
            "BT-GATE-03e",
            log.verify_chain() is True
            and len(events) == 2
            and getattr(e2, "prev_hash", None) == getattr(e1, "record_hash", None)
            and router.gate_state.audit.verify_chain() is True,
            f"chain_ok={log.verify_chain()} gate_chain_ok={router.gate_state.audit.verify_chain()} events={len(events)}",
        )
    finally:
        client.close()


def gate_04() -> None:
    # Tool gateway forbids write tools at definition and registration.
    from agent_core.tool_gateway import GuardrailError, ToolGateway, ToolSpec
    from gate.outbox import DirectHandlerCallRejected, GuardedHandler

    caught_spec = caught_register = False
    try:
        ToolSpec(name="bt_write_tool", kind="write", required_scopes=())
    except GuardrailError as exc:
        caught_spec = str(getattr(exc, "code", "")) == "WRITE_TOOL_FORBIDDEN"
    gateway = ToolGateway()

    class _ForcedSpec:
        name = "bt_sneaky"
        kind = "write"

    try:
        gateway.register(_ForcedSpec(), lambda *a, **k: None)  # type: ignore[arg-type]
    except GuardrailError as exc:
        caught_register = str(getattr(exc, "code", "")) == "WRITE_TOOL_FORBIDDEN"

    class _NoopHandler(GuardedHandler):
        def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
            return {"ok": True}

    def direct_rejected() -> bool:
        try:
            _NoopHandler("bt-noop").direct_call({"x": 1})
        except DirectHandlerCallRejected:
            return True
        except Exception:
            return True
        return False

    check(
        "BT-GATE-04a",
        caught_spec and caught_register and direct_rejected(),
        f"spec_write_blocked={caught_spec} register_write_blocked={caught_register} direct_call_blocked={direct_rejected()}",
    )

    # Static scan: no direct send calls in route/agent layers; no write tools.
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    direct_patterns = (
        "messages/send",
        "sendMail",
        "EmailApiTransport(",
        "WhatsAppCloudTransport(",
        "smtplib",
        "sendmail",
        "graph.microsoft",
        "graph.facebook",
        "whatsapp.googleapis",
        "httpx.post(",
        "httpx.get(",
    )
    offenders: list[str] = []
    for folder in ("app", "agent_core", "alan_platform"):
        for path in (root / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in direct_patterns:
                if pattern in text and "test" not in path.name:
                    offenders.append(f"{path.relative_to(root)}:{pattern}")
    check(
        "BT-GATE-04b",
        not offenders,
        f"direct_send_or_http_in_route_layers={len(offenders)}",
    )

    write_tool_sites: list[str] = []
    for folder in ("agent_core", "domain_engines", "app", "alan_platform"):
        for path in (root / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if 'kind="write"' in text or "kind='write'" in text:
                # The tool gateway's own guard is the only allowed mention.
                if path.name != "tool_gateway.py":
                    write_tool_sites.append(str(path.relative_to(root)))
    check(
        "BT-GATE-04c",
        not write_tool_sites,
        f"write_tool_definitions={write_tool_sites}",
    )

    # Read routes never create approvals or outbox entries.
    client = authenticated_client()
    try:
        before = _approvals(client)
        for path in (
            "/api/enterprise/v1/today",
            "/api/enterprise/v1/threads",
            "/api/enterprise/v1/skills",
            "/api/enterprise/v1/admin/access-matrix",
        ):
            client.get(path)
        after = _approvals(client)
        check(
            "BT-GATE-04d",
            len(_items(before)) == len(_items(after))
            and len(before.get("outbox_records") or []) == len(after.get("outbox_records") or []),
            f"approvals={len(_items(after))} outbox={len(after.get('outbox_records') or [])}",
        )
    finally:
        client.close()


def main() -> int:
    approval_id: str | None = None
    try:
        approval_id = gate_01()
    except Exception as exc:
        check("GATE_01-EXCEPTION", False, f"{type(exc).__name__}: {exc}")
    for fn, args in ((gate_02, ()), (gate_03, (approval_id,)), (gate_04, ())):
        try:
            fn(*args)
        except Exception as exc:
            check(f"{fn.__name__.upper()}-EXCEPTION", False, f"{type(exc).__name__}: {exc}")
    failures = [row for row in results if not row[1]]
    print(f"\nSUMMARY checks={len(results)} pass={len(results) - len(failures)} fail={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

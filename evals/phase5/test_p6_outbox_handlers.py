"""Work outbox handlers: Gmail/Classroom execution fail-closed and fakes."""
from __future__ import annotations

import json

import pytest

from app.outbox_handlers import ClassroomWorkHandler, WorkEmailHandler
from gate.outbox import DirectHandlerCallRejected


def test_classroom_handler_posts_with_fake_http_and_fails_on_missing_scope() -> None:
    calls = []

    def fake_http(method, url, headers, body):
        calls.append((method, url, headers, body))
        return 200, {}, b'{"id":"coursework-1"}'

    handler = ClassroomWorkHandler(
        name="classroom_post",
        env={
            "MSOE_GMAIL_ACCESS_TOKEN": "synthetic-mail-token",
            "MSOE_CONNECTOR_GOOGLE_TOKEN": "synthetic-classroom-token",
        },
        http_request=fake_http,
    )
    with pytest.raises(DirectHandlerCallRejected):
        handler.direct_call({})
    payload = {
        "channel": "google_classroom",
        "course_id": "101",
        "classroom_kind": "coursework",
        "title": "Test readiness document",
        "body": "Prepare the periodic test readiness document.",
    }
    # handler._run is internal; verify contract at boundary via dry-run helper.
    plan = handler._run(payload, dry_run=True)
    assert plan["would_post"] is True and plan["course_id"] == "101"
    result = handler._run(payload, dry_run=False)
    assert result["posted"] is True and result["provider_ref"] == "coursework-1"
    assert calls[0][0] == "POST" and calls[0][1].endswith("/v1/courses/101/courseWork")
    assert calls[0][2]["Authorization"] == "Bearer synthetic-classroom-token"
    assert json.loads(calls[0][3])["state"] == "DRAFT"
    handler._run({**payload, "classroom_kind": "announcement"}, dry_run=False)
    assert calls[1][1].endswith("/v1/courses/101/announcements")
    assert json.loads(calls[1][3])["state"] == "DRAFT"

    def denied(method, url, headers, body):
        return 403, {}, b'{"error":{"code":403}}'

    denied_handler = ClassroomWorkHandler(
        name="classroom_post",
        env={"MSOE_GMAIL_ACCESS_TOKEN": "synthetic-token"},
        http_request=denied,
    )
    with pytest.raises(Exception) as excinfo:
        denied_handler._run(payload, dry_run=False)
    assert "scope" in str(excinfo.value).lower() or "consent" in str(excinfo.value).lower()

    with pytest.raises(ValueError):
        denied_handler._run({**payload, "course_id": "None"}, dry_run=True)


def test_email_handler_requires_recipients_and_can_dry_run() -> None:
    handler = WorkEmailHandler(name="parent_circular", env={})
    base = {
        "channel": "gmail",
        "subject": "Attendance follow-up",
        "body": "Dear parent, please contact the school office.",
    }
    plan = handler._run({**base, "recipients": ["self"]}, dry_run=True)
    assert plan["would_send"] is True and plan["recipient_count"] == 1
    with pytest.raises(Exception) as excinfo:
        handler._run(base, dry_run=False)
    assert "recipient" in str(excinfo.value).lower()

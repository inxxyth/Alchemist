"""Tenant-scoped WhatsApp template registry — hermetic gate.

No database, no network, no live Meta call.  The tests pin:

* the built-in UAE en/ar pack is an explicit catalogue with APPROVED records;
* an APPROVED template stages a WhatsApp approval with opaque placeholders and
  never a student name;
* PENDING/REJECTED, unknown tenant, unknown stage and unsupported language are
  refused at staging, before any ledger or approval write;
* the variable allowlist refuses ``student_name`` and PII-shaped values;
* dispatch re-checks the registry and refuses a pending, unknown or renamed
  template without calling the provider;
* the explicit non-template send path is unchanged.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest

import attendance_comms
import attendance_policy
import messaging
from alan import whatsapp as alan_whatsapp
from alan import whatsapp_templates as registry

SCHOOL = "template-test-school"
OTHER_SCHOOL = "template-other-school"
OPEN_WINDOW = datetime(2026, 11, 21, 8, 0, tzinfo=timezone.utc)
STAGE = attendance_policy.STAGE_DAY_1


@pytest.fixture(autouse=True)
def _clean_registry_env(monkeypatch):
    """Every test starts from the in-module pack, not a developer's env."""
    monkeypatch.delenv(registry.REGISTRY_JSON_ENV, raising=False)
    monkeypatch.delenv(registry.REGISTRY_FILE_ENV, raising=False)
    monkeypatch.delenv(registry.STRICT_TENANTS_ENV, raising=False)
    monkeypatch.delenv(registry.DEFAULT_TENANT_ENV, raising=False)
    monkeypatch.setenv("MSOE_DATA_HEALTH_BREAKER", "off")
    monkeypatch.setenv("MSOE_WELFARE_SUPPRESSION", "off")
    yield


def _entry(**overrides):
    entry = {
        "school_id": SCHOOL,
        "stage": STAGE,
        "kind": "attendance",
        "language": "en",
        "name": "attendance_day1notice_v1",
        "status": "APPROVED",
        "variables": ["student_ref", "stage", "effective_days", "date"],
    }
    entry.update(overrides)
    return entry


def _config(*entries):
    return json.dumps({"templates": list(entries)})


def _student_row(**overrides):
    row = {
        "student_id": 42,
        "school_id": SCHOOL,
        "first_name": "Omar",
        "last_name": "Hassan",
        "grade_level": 6,
        "school_name": "Pytest Template School",
        "parent_full_name": "Parent Hassan",
        "parent_email": "parent@example.test",
        "parent_phone": "+971 50 987 6543",
        "preferred_language": "en",
        "family_id": SCHOOL + ":971509876543",
        "sen_exempt": False,
        "absent_dates": [date(2026, 9, 14)],
        "late_dates": [],
    }
    row.update(overrides)
    return row


class FakeApprovalStore:
    def __init__(self):
        self.calls = []

    def stage(self, action, category, reason, payload, *,
              domain=None, created_by=None):
        self.calls.append({
            "action": action,
            "category": category,
            "reason": reason,
            "payload": payload,
            "domain": domain,
            "created_by": created_by,
        })
        return "ACT-TEMPLATE-1"


def _stage(rows, *, school=SCHOOL, channel="whatsapp", language=None):
    """Stage one batch with every DB/side-effect seam mocked."""
    store = FakeApprovalStore()
    with patch("attendance_comms.ensure_attendance_schema",
               lambda *a, **k: None), \
            patch("attendance_comms._scan_rows", return_value=rows), \
            patch("attendance_comms._ledger_rows", return_value=[]), \
            patch("attendance_comms._claim_ledger",
                  return_value=(True, {"outreach_id": 1})), \
            patch("attendance_comms._attach_approval", lambda *a, **k: None), \
            patch("attendance_comms.pii_guard.load_known_student_names",
                  return_value={"Omar Hassan"}), \
            patch("attendance_comms.messaging.channel_status",
                  return_value={"channel": channel, "configured": True,
                                "detail": "ok"}), \
            patch("attendance_comms.audit_log.record", lambda *a, **k: True), \
            patch("attendance_comms._policy_clause", return_value={}), \
            patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                  return_value={"allowed_now": True, "release_at_utc": None,
                                "reason": "OPEN_WINDOW_OR_URGENT"}), \
            patch("alan.welfare.suppressed_student_ids", return_value={}):
        result = attendance_comms.stage_attendance_outreach(
            school,
            approval_store=store,
            actor="template-test",
            student_ids=[int(row["student_id"]) for row in rows],
            since=date(2026, 8, 15),
            until=date(2026, 11, 12),
            channel=channel,
            language=language,
            public_holidays={date(2026, 9, 8)},
            now_utc=OPEN_WINDOW,
        )
    return result, store


# ---------------------------------------------------------------------------
# Registry shape
# ---------------------------------------------------------------------------

def test_builtin_uae_pack_is_explicit_and_approved_for_en_and_ar() -> None:
    for language in ("en", "ar"):
        result = registry.lookup(SCHOOL, STAGE, language)
        assert result.approved, result
        assert result.found is True
        assert result.code == "OK"
        assert result.record.school_id == SCHOOL
        assert result.record.name == "attendance_day1notice_v1"
        assert result.record.status == "APPROVED"
        assert result.record.variables == (
            "student_ref", "stage", "effective_days", "date")

    family = registry.lookup(SCHOOL, STAGE, "ar", kind="family")
    assert family.approved
    assert family.record.name == "attendance_family_day1notice_v1"
    assert family.record.variables == (
        "student_refs", "stage", "effective_days", "date")

    assert registry.lookup(SCHOOL, STAGE, "fr").code == "LANGUAGE_UNSUPPORTED"
    assert registry.lookup(SCHOOL, "NOT_A_STAGE", "en").code == "STAGE_UNKNOWN"


def test_config_source_is_authoritative_for_tenants(monkeypatch) -> None:
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry()))

    assert registry.lookup(SCHOOL, STAGE, "en").approved
    assert registry.lookup(OTHER_SCHOOL, STAGE, "en").code == "TENANT_UNKNOWN"
    # A listed tenant with no Arabic record does not inherit another language.
    assert registry.lookup(SCHOOL, STAGE, "ar").code == "LANGUAGE_UNSUPPORTED"
    # A listed tenant with no Day 3 record does not inherit Day 1.
    assert registry.lookup(
        SCHOOL, attendance_policy.STAGE_DAY_3, "en").code == "STAGE_UNKNOWN"


def test_strict_tenant_mode_refuses_the_instance_pack_for_other_tenants(
        monkeypatch) -> None:
    monkeypatch.setenv(registry.STRICT_TENANTS_ENV, "1")

    assert registry.lookup(SCHOOL, STAGE, "en").code == "TENANT_UNKNOWN"
    assert registry.lookup("default", STAGE, "en").approved


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------

def test_approved_template_stages_opaque_variables_not_names() -> None:
    result, store = _stage([_student_row()])

    assert result["status"] == "STAGED", result
    assert result["counts"]["staged"] == 1
    assert len(store.calls) == 1
    payload = store.calls[0]["payload"]
    template = payload["provider_template"]

    assert payload["channel"] == "whatsapp"
    assert template["name"] == "attendance_day1notice_v1"
    assert template["language"] == "en"
    assert template["stage"] == STAGE
    assert template["status"] == "APPROVED"
    assert template["variable_names"] == [
        "student_ref", "stage", "effective_days", "date"]
    assert len(template["variables"]) == 4
    assert template["variables"][0].startswith("STU-")
    assert template["variables"][1] == STAGE
    assert template["variables"][2] == "1.0"
    assert template["variables"][3] == "2026-09-14"
    serialized = json.dumps(template["variables"])
    assert "Omar" not in serialized
    assert "Hassan" not in serialized
    # The body path is unchanged and still carries the scrubbed notice.
    assert "Omar" in payload["body"]


@pytest.mark.parametrize("status,registry_code", [
    ("PENDING", "TEMPLATE_PENDING"),
    ("REJECTED", "TEMPLATE_REJECTED"),
])
def test_pending_or_rejected_template_refuses_staging(
        monkeypatch, status, registry_code) -> None:
    school = f"template-{status.lower()}-school"
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry(
        school_id=school, status=status)))

    result, store = _stage(
        [_student_row(school_id=school)], school=school)

    assert result["status"] == "NO_STAGE", result
    assert result["counts"]["refused"] == 1
    assert result["counts"]["staged"] == 0
    assert result["refusal_code"] == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    assert store.calls == []
    item = result["items"][0]
    assert item["status"] == "REFUSED"
    assert item["reason_code"] == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    assert status in item["detail"]
    assert "Nothing was staged or sent" in item["detail"]
    assert registry.lookup(school, STAGE, "en").code == registry_code


def test_unknown_tenant_stage_or_language_refuses_staging(
        monkeypatch) -> None:
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry()))

    result, store = _stage(
        [_student_row(school_id=OTHER_SCHOOL)], school=OTHER_SCHOOL)

    assert result["status"] == "NO_STAGE", result
    assert store.calls == []
    assert result["refusal_code"] == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    item = result["items"][0]
    assert item["status"] == "REFUSED"
    assert item["reason_code"] == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    assert "No WhatsApp templates are registered" in item["detail"]
    assert "Nothing was staged or sent" in item["detail"]

    with pytest.raises(registry.TemplateNotApproved) as excinfo:
        registry.require_approved(OTHER_SCHOOL, STAGE, "en")
    assert excinfo.value.code == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    assert excinfo.value.detail["registry_code"] == "TENANT_UNKNOWN"


def test_unsupported_language_refuses_staging(monkeypatch) -> None:
    # A tenant that has English but no Arabic template cannot fall back to
    # English for an Arabic request.
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry()))

    result, store = _stage([_student_row()], language="ar")

    assert result["status"] == "NO_STAGE", result
    assert store.calls == []
    assert result["items"][0]["reason_code"] == (
        "WHATSAPP_TEMPLATE_NOT_APPROVED")
    assert "language" in result["items"][0]["detail"]


def test_alan_stage_surfaces_a_typed_template_refusal() -> None:
    canned = {
        "batch_id": "ATTB-TEST",
        "count": 1,
        "counts": {"staged": 0, "refused": 1},
        "items": [{
            "student_id": 42,
            "status": "REFUSED",
            "reason_code": "WHATSAPP_TEMPLATE_NOT_APPROVED",
            "detail": "No APPROVED WhatsApp template for this stage. "
                      "Nothing was staged or sent.",
            "template_refusal": {"registry_code": "TEMPLATE_PENDING"},
        }],
    }
    with patch.object(alan_whatsapp, "consent_state",
                      return_value={"granted": True}), \
            patch.object(alan_whatsapp.attendance_comms,
                         "stage_attendance_outreach", return_value=canned), \
            patch.object(alan_whatsapp, "_audit"):
        with pytest.raises(alan_whatsapp.WhatsAppError) as excinfo:
            alan_whatsapp.stage(
                SCHOOL, approval_store=FakeApprovalStore(), actor="test",
                student_ids=[42], now_utc=OPEN_WINDOW)

    assert excinfo.value.code == "TEMPLATE_NOT_APPROVED"
    assert "Nothing was staged" in excinfo.value.message


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------

def test_variable_allowlist_rejects_a_student_name() -> None:
    record = registry.require_approved(SCHOOL, STAGE, "en")

    with pytest.raises(registry.TemplateVariableError) as excinfo:
        registry.build_variables(record, {
            "student_ref": "STU-ABCDEF1234",
            "stage": STAGE,
            "effective_days": "1.0",
            "date": "2026-09-14",
            "student_name": "Omar Hassan",
        })
    assert excinfo.value.code == "WHATSAPP_TEMPLATE_VARIABLE_NOT_ALLOWED"
    assert "student_name" in excinfo.value.message
    assert "Nothing was staged or sent" in excinfo.value.message

    with pytest.raises(registry.TemplateVariableError) as pii:
        registry.build_variables(record, {
            "student_ref": "parent@example.test",
            "stage": STAGE,
            "effective_days": "1.0",
            "date": "2026-09-14",
        })
    assert pii.value.code == "WHATSAPP_TEMPLATE_VARIABLE_PII"


def test_staging_refuses_when_a_name_reaches_the_fact_builder() -> None:
    with patch.object(attendance_comms, "_template_facts", return_value={
            "student_ref": "STU-ABCDEF1234",
            "stage": STAGE,
            "effective_days": "1.0",
            "date": "2026-09-14",
            "student_name": "Omar Hassan"}):
        template, refusal = attendance_comms._resolve_provider_template(
            SCHOOL, STAGE, "en", _student_row())

    assert template is None
    assert refusal["code"] == "WHATSAPP_TEMPLATE_VARIABLE_REFUSED"
    assert refusal["registry_code"] == (
        "WHATSAPP_TEMPLATE_VARIABLE_NOT_ALLOWED")
    assert "student_name" in refusal["detail"]


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

class _Response:
    def read(self):
        return b'{"messages":[{"id":"wamid.TEMPLATE"}]}'

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _staged_payload(school=SCHOOL, *, name=None, language="en",
                    stage=STAGE, kind="attendance") -> dict:
    template_name = name or registry.stage_template_name(
        stage, family=(kind == "family"))
    lookup = registry.lookup(school, stage, language, kind=kind)
    variable_names = (list(lookup.record.variables) if lookup.record
                      else ["student_ref", "stage", "effective_days", "date"])
    return {
        "school_id": school,
        "to": "+971 50 987 6543",
        "body": "Synthetic body",
        "provider_template": {
            "name": template_name,
            "language": language,
            "stage": stage,
            "kind": kind,
            "status": "APPROVED",
            "variable_names": variable_names,
            "variables": ["STU-ABCDEF1234", stage, "1.0", "2026-09-14"],
        },
    }


def _deliver(payload, *, mode=None, seen=None):
    seen = [] if seen is None else seen

    def fake_opener(request, timeout=None):
        seen.append(json.loads(request.data.decode()))
        return _Response()

    env = {"MSOE_WHATSAPP_TOKEN": "token",
           "MSOE_WHATSAPP_PHONE_NUMBER_ID": "123456"}
    with patch.dict(os.environ, env, clear=False):
        result = messaging.deliver_whatsapp(
            payload, approval_id="ACT-TEMPLATE-1",
            opener=fake_opener, mode=mode)
    return result, seen


def test_dispatch_sends_only_a_registry_approved_template() -> None:
    result, seen = _deliver(_staged_payload())

    assert result["template"] == "attendance_day1notice_v1"
    assert result["template_status"] == "APPROVED"
    assert len(seen) == 1
    assert seen[0]["type"] == "template"
    assert seen[0]["template"]["name"] == "attendance_day1notice_v1"
    parameters = seen[0]["template"]["components"][0]["parameters"]
    assert [row["text"] for row in parameters] == [
        "STU-ABCDEF1234", STAGE, "1.0", "2026-09-14"]


def test_dispatch_refuses_a_renamed_template_without_calling_provider() -> None:
    payload = _staged_payload(name="attendance_day1notice_v2")
    seen: list = []

    with pytest.raises(messaging.TemplateNotApproved) as excinfo:
        _deliver(payload, seen=seen)

    assert excinfo.value.code == "WHATSAPP_TEMPLATE_NAME_MISMATCH"
    assert excinfo.value.detail["staged_name"] == "attendance_day1notice_v2"
    assert "Nothing was sent" in excinfo.value.message
    assert seen == []


def test_dispatch_refuses_a_pending_template(monkeypatch) -> None:
    school = "template-dispatch-pending"
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry(
        school_id=school, status="PENDING")))
    seen: list = []

    with pytest.raises(messaging.TemplateNotApproved) as excinfo:
        _deliver(_staged_payload(school=school), seen=seen)

    assert excinfo.value.code == "WHATSAPP_TEMPLATE_NOT_APPROVED"
    assert excinfo.value.detail["registry_code"] == "TEMPLATE_PENDING"
    assert "Nothing was staged or sent" in excinfo.value.message
    assert seen == []


def test_dispatch_refuses_an_unknown_tenant(monkeypatch) -> None:
    monkeypatch.setenv(registry.REGISTRY_JSON_ENV, _config(_entry()))
    seen: list = []

    with pytest.raises(messaging.TemplateNotApproved) as excinfo:
        _deliver(_staged_payload(school=OTHER_SCHOOL), seen=seen)

    assert excinfo.value.detail["registry_code"] == "TENANT_UNKNOWN"
    assert seen == []


def test_dispatch_refuses_pii_shaped_template_values() -> None:
    payload = _staged_payload()
    payload["provider_template"]["variables"][0] = "parent@example.test"
    seen: list = []

    with pytest.raises(messaging.TemplateNotApproved) as excinfo:
        _deliver(payload, seen=seen)

    assert excinfo.value.code == "WHATSAPP_TEMPLATE_VARIABLE_REFUSED"
    assert excinfo.value.detail["registry_code"] == (
        "WHATSAPP_TEMPLATE_VARIABLE_PII")
    assert seen == []


def test_explicit_non_template_send_is_unchanged() -> None:
    result, seen = _deliver(
        {"to": "+971 50 987 6543", "body": "hello parent"})

    assert len(seen) == 1
    assert seen[0]["type"] == "text"
    assert result["template"] is None
    assert result["template_status"] is None
    assert result["message_id"] == "wamid.TEMPLATE"

    # An explicit text mode is a deliberate non-template send, not a silent
    # downgrade of the approved template above.
    explicit, seen_text = _deliver(_staged_payload(), mode="text")
    assert seen_text[0]["type"] == "text"
    assert explicit["template"] is None

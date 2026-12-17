"""P3.2 — connector SDK, schema discovery, certification and drift handling."""

from __future__ import annotations

import pytest

from alan_platform.tenancy import TenantViolation
from connectors.certified.synthetic_adapter import SyntheticCertifiedAdapter
from connectors.discovery.agent import DiscoveryError, SchemaDiscoveryAgent
from connectors.sdk.http_client import (
    BearerAuth,
    HeaderAuth,
    HttpClientError,
    SdkHttpClient,
    redact_headers,
)
from connectors.sdk.manifest import ConnectorManifest
from connectors.sdk.mapping import FieldMapping, MappingError, MappingSpec
from connectors.sdk.signing import (
    ConnectorCertifier,
    PackageError,
    PackageFile,
    PackageSigner,
    SupplyChainScanner,
)
from connectors.sdk.testkit import FakeTransport, contract_report
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _manifest(tier: int = 1) -> ConnectorManifest:
    return ConnectorManifest(
        connector_id="synthetic_sis",
        version="1.0.0",
        owner="synthetic-owner",
        tier=tier,
        auth_methods=("oauth2",),
        scopes=("read:students", "read:attendance"),
        data_classes=("D2", "D3"),
        field_pii_map={"student_name": "D3", "guardian_email": "D3"},
        read_entities=("students",),
        write_actions=() if tier == 3 else ("stage_draft",),
        webhook_support=False,
        rate_limits={"requests_per_minute": 60},
        pagination=True,
        backfill=True,
        test_sandbox=True,
        health_checks=("auth", "schema"),
        known_limitations=("synthetic test fixture only",),
        certification_status="synthetic-test",
    )


def _mapping_spec() -> MappingSpec:
    return MappingSpec(
        connector_id="synthetic_sis",
        entity="students",
        fields=(
            FieldMapping("id", "record_id", "strip", "D1", True),
            FieldMapping("student_id", "student_id", "strip", "D3", True),
            FieldMapping("email", "guardian_email", "lower", "D3"),
            FieldMapping("score", "assessment_score", "int", "D2"),
            FieldMapping("updated_at", "updated_at", "date_iso", "D1"),
        ),
        dq_checks=("required:student_id", "unique:student_id", "non_negative:assessment_score"),
    )


def test_mapping_spec_transforms_masks_pii_and_reports_dq_findings():
    spec = _mapping_spec()
    rows = [
        {"id": "1", "student_id": "S001", "email": "SYNTHETIC@EXAMPLE.TEST", "score": "88", "updated_at": "2026-12-01T10:00:00Z"},
        {"id": "2", "student_id": "S002", "email": "other@example.test", "score": "91", "updated_at": "2026-12-01T10:01:00Z"},
    ]
    mapped = spec.apply_row(rows[0])
    assert mapped["guardian_email"] == "synthetic@example.test"
    assert mapped["assessment_score"] == 88
    assert spec.apply_row(rows[0], mask_pii=True)["guardian_email"] == "***"
    report = spec.dq_report(rows)
    assert report["ok"] is True and report["mapped_count"] == 2
    bad = spec.dq_report(
        [
            {"id": "1", "student_id": "S001", "email": "a@example.test", "score": "-2", "updated_at": "2026-12-01"},
            {"id": "2", "student_id": "S001", "email": "b@example.test", "score": "5", "updated_at": "2026-12-01"},
        ]
    )
    codes = {finding["code"] for finding in bad["findings"]}
    assert bad["ok"] is False
    assert {"DUPLICATE", "NEGATIVE"} <= codes
    view = spec.canonical_view()
    assert view["read_only"] is True
    with pytest.raises(MappingError):
        FieldMapping("bad field", "target")

    with pytest.raises(MappingError):
        MappingSpec(
            connector_id="x",
            entity="students",
            fields=(FieldMapping("a", "x"), FieldMapping("b", "x")),
        )


def test_http_client_retries_with_backoff_redacts_secrets_and_paginates():
    auth = BearerAuth(token="synthetic-token-value")
    assert "synthetic-token-value" not in repr(auth)
    assert redact_headers({"Authorization": "Bearer secret", "Accept": "application/json"}) == {
        "Authorization": "<redacted>",
        "Accept": "application/json",
    }
    sleeps: list[float] = []
    transport = FakeTransport(
        {
            ("GET", "https://fake.connector.test/students"): [
                (503, {"error": "busy"}),
                (429, {"error": "slow down"}),
                (200, {"items": ["a"]}),
            ],
        }
    )
    client = SdkHttpClient(
        transport=transport,
        base_url="https://fake.connector.test",
        auth=auth,
        timeout=5,
        max_retries=3,
        backoff_base=0.1,
        sleep=sleeps.append,
    )
    assert client.request_json("GET", "/students") == {"items": ["a"]}
    assert sleeps == [0.1, 0.2]
    assert all(req.timeout == 5 for req in transport.requests)
    assert all(req.headers["authorization"] == "<redacted>" for req in transport.requests)
    assert "secret" not in str([vars(req) for req in transport.requests]).replace("<redacted>", "")

    # Non-retryable errors fail fast; absolute URLs are rejected.
    failing = SdkHttpClient(
        transport=FakeTransport({("GET", "https://fake.connector.test/bad"): [(400, {"error": "bad"})]}),
        base_url="https://fake.connector.test",
        sleep=lambda _s: None,
    )
    with pytest.raises(HttpClientError, match="status 400"):
        failing.request_json("GET", "/bad")
    with pytest.raises(HttpClientError, match="absolute URLs"):
        failing.request_json("GET", "https://evil.example/steal")
    with pytest.raises(HttpClientError):
        SdkHttpClient(transport=transport, base_url="http://insecure.example")

    pages = FakeTransport(
        {
            ("GET", "https://fake.connector.test/students"): [
                (200, {"items": [1, 2], "next_cursor": "c2"}),
                (200, {"items": [3], "next_cursor": None}),
            ]
        }
    )
    paginating = SdkHttpClient(
        transport=pages,
        base_url="https://fake.connector.test",
        auth=HeaderAuth("x-api-key", "synthetic-key"),
        sleep=lambda _s: None,
    )
    assert paginating.paginate("/students") == (1, 2, 3)
    assert pages.requests[1].params == {"cursor": "c2"}

    looping = FakeTransport(
        {("GET", "https://fake.connector.test/students"): [(200, {"items": [], "next_cursor": "same"})]}
    )
    with pytest.raises(HttpClientError, match="repeated"):
        SdkHttpClient(transport=looping, base_url="https://fake.connector.test", sleep=lambda _s: None).paginate("/students")


def test_connector_contract_fake_server_signing_scanning_and_certification():
    manifest = _manifest(tier=1)
    adapter = SyntheticCertifiedAdapter(
        manifest,
        {"students": ({"id": "1", "student_id": "S001", "score": 80}, {"id": "2", "student_id": "S002", "score": 90})},
    )
    report = contract_report(
        adapter,
        mapping=_mapping_spec(),
        sample_rows=(
            {"id": "1", "student_id": "S001", "email": "a@example.test", "score": "80", "updated_at": "2026-12-01"},
            {"id": "2", "student_id": "S002", "email": "b@example.test", "score": "90", "updated_at": "2026-12-01"},
        ),
    )
    assert report["passed"] is True
    assert {check["check"] for check in report["checks"]} >= {
        "manifest_production_eligible",
        "write_fails_closed",
        "dq_report_ok",
    }

    signer = PackageSigner(key="synthetic-signing-key-32-bytes-001")
    package = signer.build(
        manifest,
        (
            PackageFile("manifest.yaml", "connector_id: synthetic_sis\n"),
            PackageFile("adapter.py", "def read_students(client):\n    return client.request_json('GET', '/students')\n"),
        ),
    )
    assert signer.verify(package) is True
    scanner = SupplyChainScanner()
    assert scanner.scan(package).clean is True

    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    actor = make_actor(roles=("it_admin",))
    certifier = ConnectorCertifier(signer=signer, scanner=scanner)
    record = certifier.certify(actor, package, contract=report, audit=audit, now=clock())
    assert record.certification_status == "certified-synthetic"
    assert record.scan_clean and record.contract_passed

    # Tampering breaks signature and scan catches forbidden code/secrets/PII.
    tampered = signer.build(
        manifest,
        (
            PackageFile("manifest.yaml", "connector_id: synthetic_sis\n"),
            PackageFile("adapter.py", "import selenium\nAPI_KEY = 'sk-1234567890abcdef123456'\ncontact: real@example.com\n"),
        ),
    )
    assert signer.verify(tampered) is True
    scan = scanner.scan(tampered)
    assert not scan.clean
    codes = {f.code for f in scan.findings}
    assert {"FORBIDDEN_CAPABILITY", "SECRET_PATTERN", "PII_EMAIL"} <= codes
    with pytest.raises(PackageError):
        certifier.certify(actor, tampered, contract=report, audit=audit, now=clock())
    edited = PackageFile("adapter.py", "print('changed')\n")
    forged = type(package)(
        connector_id=package.connector_id,
        version=package.version,
        manifest=package.manifest,
        files=(package.files[0], edited),
        digest=package.digest,
        signature=package.signature,
        key_id=package.key_id,
    )
    assert signer.verify(forged) is False


def test_schema_discovery_end_to_end_with_gate_approval_masking_and_drift_pause():
    clock = Clock(AS_OF)
    audit, approvals, _dispatcher = gate_stack(clock)
    agent = SchemaDiscoveryAgent(audit=audit, approvals=approvals, clock=clock)
    proposer = make_actor(roles=("it_admin",))
    data_owner = make_actor(roles=("principal",), actor_id="syn-data-owner")
    other_school = make_actor(school_key="beta", roles=("it_admin",))

    with pytest.raises(DiscoveryError):
        agent.connect_read_only(
            proposer,
            connector_id="synthetic_sis",
            source={"students": []},
            credentials_ref="SYNTHETIC_SIS_TOKEN",
            scopes=("read:students", "write:students"),
        )
    with pytest.raises(DiscoveryError):
        agent.connect_read_only(
            proposer,
            connector_id="synthetic_sis",
            source={"students": []},
            credentials_ref="sk-live-secret-not-allowed",
            scopes=("read:students",),
        )
    session = agent.connect_read_only(
        proposer,
        connector_id="synthetic_sis",
        source={
            "students": (
                {"id": "1", "student_id": "S001", "email": "synthetic1@example.test", "phone": "+971500000001", "score": "88", "updated_at": "2026-12-01"},
                {"id": "2", "student_id": "S002", "email": "synthetic2@example.test", "phone": "+971500000002", "score": "91", "updated_at": "2026-12-01"},
                {"id": "3", "student_id": "S003", "email": "synthetic3@example.test", "phone": "+971500000003", "score": "79", "updated_at": "2026-12-01"},
            ),
            "staff": ({"id": "t1"},),
        },
        credentials_ref="SYNTHETIC_SIS_TOKEN",
        scopes=("read:students", "read:staff"),
    )
    sid = session["session_id"]
    with pytest.raises(DiscoveryError):
        agent.introspect(other_school, session_id=sid, entity="students")

    snapshot = agent.introspect(proposer, session_id=sid, entity="students")
    dumped = str(snapshot.to_dict())
    assert "synthetic1@example.test" not in dumped
    assert "+971500000001" not in dumped
    assert "***@***" in dumped and "***" in dumped
    assert snapshot.row_count == 3
    by_name = {c.name: c for c in snapshot.columns}
    assert by_name["student_id"].pii_class == "D3" and by_name["student_id"].candidate_key
    assert by_name["email"].masked and by_name["phone"].masked
    assert snapshot.sample_rows[0]["id"] == "1"

    proposal = agent.propose_mappings(proposer, session_id=sid, entity="students")
    assert proposal.status == "proposed"
    assert proposal.human_questions
    assert 0.0 < proposal.confidence <= 1.0
    view = agent.canonical_view(proposal)
    assert view.read_only is True
    assert "unique:student_id" in view.dq_checks and "non_negative:assessment_score" in view.dq_checks

    # Claims are refused until a mapping is approved and published.
    assert agent.claim_decision(proposer, connector_id="synthetic_sis", entity="students")["allowed"] is False
    approval = agent.stage_approval(proposer, proposal_id=proposal.proposal_id)
    # Shadow sync works before approval, but publish refuses without approval.
    report = agent.shadow_sync(proposer, proposal_id=proposal.proposal_id)
    assert report.reconciled is True and report.mapped_rows == 3
    with pytest.raises(DiscoveryError):
        agent.publish(
            proposer,
            proposal_id=proposal.proposal_id,
            approval_id=approval.id,
            report_id=report.report_id,
        )
    approvals.approve(data_owner, approval.id, reason="synthetic data owner approved", now=clock())
    publication = agent.publish(
        proposer,
        proposal_id=proposal.proposal_id,
        approval_id=approval.id,
        report_id=report.report_id,
        now=clock(),
    )
    assert publication.version == 1
    decision = agent.claim_decision(proposer, connector_id="synthetic_sis", entity="students")
    assert decision["allowed"] is True and decision["state"] == "active"

    # Unchanged schema monitor is quiet.
    assert agent.monitor_schema(proposer, session_id=sid, entity="students") is None

    # Schema drift pauses affected claims and opens a change request.
    drifted = agent.connect_read_only(
        proposer,
        connector_id="synthetic_sis",
        source={
            "students": (
                {"id": "1", "student_id": "S001", "email": "synthetic1@example.test", "phone": "+971500000001", "score": "88", "updated_at": "2026-12-01", "new_column": "x"},
                {"id": "2", "student_id": "S002", "email": "synthetic2@example.test", "phone": "+971500000002", "score": "91", "updated_at": "2026-12-01", "new_column": "y"},
            )
        },
        credentials_ref="SYNTHETIC_SIS_TOKEN",
        scopes=("read:students",),
    )
    change = agent.monitor_schema(proposer, session_id=drifted["session_id"], entity="students", now=clock())
    assert change is not None and change.status == "open"
    assert "added:new_column" in change.details
    paused = agent.claim_decision(proposer, connector_id="synthetic_sis", entity="students")
    assert paused["allowed"] is False and paused["state"] == "paused"
    assert paused["request_id"] == change.request_id

    # Re-verification requires a new approved mapping and resumes claims.
    new_proposal = agent.propose_mappings(proposer, session_id=drifted["session_id"], entity="students")
    new_approval = agent.stage_approval(proposer, proposal_id=new_proposal.proposal_id)
    approvals.approve(data_owner, new_approval.id, reason="drift reviewed", now=clock())
    new_report = agent.shadow_sync(proposer, proposal_id=new_proposal.proposal_id)
    assert new_report.reconciled is True
    new_publication = agent.publish(
        proposer,
        proposal_id=new_proposal.proposal_id,
        approval_id=new_approval.id,
        report_id=new_report.report_id,
        now=clock(),
    )
    assert new_publication.version == 2
    resumed = agent.claim_decision(proposer, connector_id="synthetic_sis", entity="students")
    assert resumed["allowed"] is True and resumed["version"] == 2
    resolved = agent.change_requests(proposer)
    assert resolved[0].status == "resolved"
    assert resolved[0].resolution_proposal_id == new_proposal.proposal_id
    event_types = {event.event_type for event in audit.for_tenant(proposer.group_id, proposer.school_id)}
    assert {
        "connector.discovery_connected",
        "connector.schema_introspected",
        "connector.mapping_proposed",
        "connector.shadow_sync",
        "connector.mapping_published",
        "connector.schema_drift",
    } <= event_types

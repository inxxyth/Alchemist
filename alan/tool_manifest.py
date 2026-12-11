"""Alan native-tool manifest — one row per capability, one contract per row.

Day 1 does not implement the orchestrator. It fixes the vocabulary the Day 6
wiring must obey, so "every service is a native Alan tool" is checkable now
rather than asserted later.

Rules encoded here and enforced by ``validate_manifest()``:

1. every existing Alchemist service has at least one tool;
2. every tool declares a permission, an effect and an evidence contract;
3. the effect is ``read`` or ``propose`` — there is no ``write`` tool, and a
   tool name may not contain ``send``, ``submit``, ``execute`` or ``approve``;
4. a ``propose`` tool names the approval action it stages, or declares that it
   is not wired yet;
5. every tool that exists in ``agent/tools.py`` today is present here with the
   same permission and the same effect.

Deliberate naming decision: the connector catalogue in CONNECTORS-VOICE.md §3.6
lists ``connector.gmail.send`` and ``connector.whatsapp.send``. Those names
cannot exist as Alan tools, because a send tool is a direct-send path. The
manifest exposes ``connector.<id>.stage_send`` instead: a propose tool that
stages an approval, with the outbox still the only sender.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

import auth_gibbon

TOOL_EFFECTS: tuple[str, ...] = ("read", "propose")

# Actions the existing approval/outbox path really stages.  Every value here is
# a literal passed to ``approval_store.stage(...)`` (or a module constant whose
# value is); ``test_alan_tool_manifest.py`` greps the repository to prove it, so
# an invented action cannot survive.  Audit-detail strings such as
# ``PUBLISH_STAGED`` are deliberately absent: they are not staged actions.
STAGE_ACTIONS: frozenset[str] = frozenset({
    "SEND_PARENT_NOTIFICATION",
    "SEND_FAMILY_DIGEST",
    "UPDATE_ATTENDANCE_EXCUSED",
    "SYNC_ATTENDANCE",
    "PUBLISH_GRADING_RESULT",
    "REVIEW_GRADE_ANOMALY",
    "SYNC_SEN_TO_ESIS_PASS",
    "SYNC_VERIFIED_GRADES",
    "CLINIC_ADMINISTER_MEDICATION",
    "APPLY_CLINIC_ATTENDANCE_EFFECT",
})

# The evidence vocabulary.  A tool may only promise keys that a caller can
# actually verify against a row, a file hash or a stored session.
EVIDENCE_KEYS: frozenset[str] = frozenset({
    "source", "as_of", "query_hash", "row_count", "run_id",
    "clause_id", "graph_path", "policy_pack_version",
    "template_id", "template_version", "spec_hash", "sha256", "bytes",
    "artifact_id", "message_id", "timestamp", "pii_safe_summary",
    "session_id", "provider", "transcript_ref",
    "scope", "key", "action_id", "plan_version", "student_id",
})

READ_EVIDENCE: tuple[str, ...] = ("source", "as_of", "query_hash", "row_count")
PROPOSE_EVIDENCE: tuple[str, ...] = ("source", "as_of", "row_count", "action_id")
ARTIFACT_EVIDENCE: tuple[str, ...] = (
    "template_id", "template_version", "spec_hash", "sha256", "bytes", "as_of",
)
CONNECTOR_EVIDENCE: tuple[str, ...] = (
    "source", "message_id", "timestamp", "pii_safe_summary", "as_of",
)
VOICE_EVIDENCE: tuple[str, ...] = ("session_id", "provider", "transcript_ref", "as_of")
MEMORY_EVIDENCE: tuple[str, ...] = ("scope", "key", "as_of")

# A tool's final segment may not *be* one of these verbs.  `<service>.stage_send`
# and `<service>.stage_submit` are allowed because they stage an approval; a bare
# `.send` / `.submit` would be a direct action, which Alan must never have.
FORBIDDEN_ACTIONS: tuple[str, ...] = ("send", "submit", "execute", "approve", "write")


@dataclass(frozen=True)
class ServiceContract:
    key: str
    label: str
    owns: str
    first_wired: str  # the Alan day that wires it


@dataclass(frozen=True)
class ToolContract:
    name: str
    service: str
    summary: str
    permission: str
    effect: str
    evidence: tuple[str, ...]
    idempotent: bool = True
    implemented: bool = False       # present in agent/tools.py today
    stage_action: Optional[str] = None
    pending_day: Optional[str] = None
    notes: str = ""

    def is_wired(self) -> bool:
        return self.implemented


SERVICES: tuple[ServiceContract, ...] = (
    ServiceContract("roster", "Roster / SIS", "students, staff, enrolment, sync status", "Day 2"),
    ServiceContract("compliance", "Compliance & safeguarding", "risk scan, policy, graph evidence, parent drafts", "Day 2"),
    ServiceContract("curriculum", "Curriculum", "harmonisation, lesson plan, rubric", "Day 4"),
    ServiceContract("substitutes", "Substitutes", "cover ranking, leave, dispatch", "Day 6"),
    ServiceContract("executive", "Executive", "grounded leadership questions, catalogue", "Day 2"),
    ServiceContract("clinic", "Clinic", "episodes, patterns, medication gate, follow-ups", "Day 6"),
    ServiceContract("grading", "Grading", "queue, summaries, rubric gaps, analytics, publish", "Day 6"),
    ServiceContract("sen", "SEN / Inclusion", "profiles, gaps, binder, PASS staging", "Day 3"),
    ServiceContract("portal", "Portal", "prepare, status, evidence, staged submit", "Day 7"),
    ServiceContract("comms", "Comms", "WhatsApp cluster, family inbox, email draft", "Day 2"),
    ServiceContract("approvals", "Approvals & audit", "the human gate and the audit trail", "Day 2"),
    ServiceContract("attendance", "Attendance outreach", "scan, classify, staged outreach", "Day 6"),
    ServiceContract("timetable", "Timetable", "read, self-view, disruption repair", "Day 6"),
    ServiceContract("sports", "Sports / PE", "houses, categories, entries, team sheet", "Day 7"),
    ServiceContract("connectors", "Connectors", "Gmail, WhatsApp, Calendar, Drive, health", "Day 2"),
    ServiceContract("voice", "Voice", "push-to-talk session, transcript, call assist", "Day 8"),
    ServiceContract("artifacts", "Artifacts", "DOCX, XLSX, PPTX, PDF, listing", "Day 3"),
    ServiceContract("memory", "Memory", "non-authoritative preferences", "Day 2"),
    ServiceContract("worklog", "Worklog / ROI", "work done, hours returned", "Day 3"),
    ServiceContract("dashboard", "Dashboard", "overview summary, infographics, brief", "Day 2"),
)

SERVICE_KEYS: frozenset[str] = frozenset(service.key for service in SERVICES)


def _read(name: str, service: str, summary: str, permission: str,
          *, implemented: bool = False,
          evidence: tuple[str, ...] = READ_EVIDENCE) -> ToolContract:
    return ToolContract(
        name=name, service=service, summary=summary, permission=permission,
        effect="read", evidence=evidence, implemented=implemented,
    )


def _propose(name: str, service: str, summary: str, permission: str,
             *, implemented: bool = False,
             stage_action: Optional[str] = None,
             pending_day: Optional[str] = None,
             evidence: tuple[str, ...] = PROPOSE_EVIDENCE,
             idempotent: bool = True,
             notes: str = "") -> ToolContract:
    return ToolContract(
        name=name, service=service, summary=summary, permission=permission,
        effect="propose", evidence=evidence, implemented=implemented,
        stage_action=stage_action, pending_day=pending_day, idempotent=idempotent,
        notes=notes,
    )


TOOLS: tuple[ToolContract, ...] = (
    # --- roster ------------------------------------------------------------
    _read("roster.query", "roster", "Read the canonical roster for one school.", "dashboard", implemented=True),
    _read("sis.status", "roster", "Host adapter and sync status.", "dashboard"),
    _read("sis.sync_health", "roster", "Sync age, dead letters and watermark.", "dashboard"),
    _read("student.search", "roster", "Resolve a student by name, grade or id.", "dashboard"),

    # --- compliance --------------------------------------------------------
    _read("risk.scan", "compliance", "Evidence-backed risk queue.", "compliance", implemented=True),
    _read("policy.lookup", "compliance", "Policy clauses for a risk type; never invented.", "compliance", implemented=True),
    _read("policy.search", "compliance",
          "Search the loaded pack for real clauses; a miss is a grounded zero.",
          "compliance", implemented=True,
          evidence=("source", "as_of", "row_count", "clause_id",
                    "policy_pack_version")),
    _read("safeguarding.prevention_plan", "compliance",
          "Read-only substance-misuse prevention plan grounded in safeguarding clauses.",
          "compliance", implemented=True,
          evidence=("source", "as_of", "row_count", "clause_id",
                    "policy_pack_version")),
    _read("policy.get", "compliance",
          "Read one exact loaded clause by file:number; a miss is a gap.",
          "compliance", implemented=True,
          evidence=("source", "as_of", "row_count", "clause_id",
                    "policy_pack_version")),
    _read("graph.evidence_path", "compliance", "Student→RiskFlag→Standard→Policy path.", "graph", implemented=True),
    _propose("notification.draft", "compliance", "Draft one parent notification and stage approval.", "approvals",
             implemented=True, stage_action="SEND_PARENT_NOTIFICATION"),

    # --- curriculum --------------------------------------------------------
    _read("rubric.evaluate", "curriculum", "Evaluate deterministic rubric answers.", "curriculum", implemented=True),
    _read("curriculum.harmonize", "curriculum", "Align a lesson to the school framework.", "curriculum"),
    _read("lesson.plan", "curriculum", "Structured lesson plan from evidence.",
          "curriculum", implemented=True,
          evidence=("template_id", "spec_hash", "as_of", "row_count")),
    _read("rubric.generate", "curriculum", "Rubric draft from standards.", "curriculum"),

    # --- substitutes -------------------------------------------------------
    _read("substitute.rank", "substitutes", "Rank internal cover candidates.", "substitutes", implemented=True),
    _read("staff.leave.summary", "substitutes", "Teacher leave days in a school-week window.", "executive", implemented=True),
    _read("leave.request", "substitutes", "Read a leave request and its constraints.", "substitutes"),
    _propose("cover.assign", "substitutes", "Stage a cover assignment for approval.", "substitutes",
             pending_day="Day 6"),

    # --- executive ---------------------------------------------------------
    _read("executive.ask", "executive", "Grounded leadership answer or refusal.", "executive"),
    _read("executive.catalog", "executive", "The questions the service can answer.", "executive"),

    # --- clinic ------------------------------------------------------------
    _read("clinic.visits.summary", "clinic", "Distinct visitors and visits in a school-week window.", "clinic", implemented=True),
    _read("clinic.timeline", "clinic", "Closed-episode timeline for one student.", "clinic", implemented=True),
    _read("clinic.pattern_scan", "clinic", "Visits and patterns across a cohort.", "clinic", implemented=True),
    _read("clinic.medication_check", "clinic", "Consent, allergy and medication gate.", "clinic", implemented=True),
    _propose("clinic.notification_draft", "clinic", "Draft a family follow-up from coded facts.", "clinic",
             implemented=True, stage_action="SEND_PARENT_NOTIFICATION"),
    _read("clinic.evidence_pack", "clinic", "Evidence pack for one episode.", "clinic", implemented=True),
    _read("clinic.followup", "clinic", "Follow-ups due, read-only.", "clinic"),

    # --- grading -----------------------------------------------------------
    _read("grading.queue_scan", "grading", "Submissions awaiting moderation.", "curriculum", implemented=True),
    _read("grading.submission_summary", "grading", "One submission with rubric gaps.", "curriculum", implemented=True),
    _read("grading.rubric_gap_scan", "grading", "Rubric gaps across a section.", "curriculum", implemented=True),
    _read("grading.analytics", "grading", "Aggregate analytics with evidence.", "curriculum", implemented=True),
    _propose("grading.publish", "grading", "Stage a moderation result for publish approval.", "curriculum",
             pending_day="Day 6", stage_action="PUBLISH_GRADING_RESULT"),

    # --- SEN ---------------------------------------------------------------
    _read("sen.profile", "sen", "SEN profile and tier.", "compliance"),
    _read("sen.gaps", "sen", "IEP and intervention gaps.", "compliance",
          implemented=True,
          evidence=("source", "as_of", "row_count", "policy_pack_version")),
    _read("sen.binder", "sen", "Binder index for one student or grade.", "compliance"),
    _propose("sen.pass_sync", "sen", "Stage a PASS sync for approval.", "compliance",
             pending_day="Day 3", stage_action="SYNC_SEN_TO_ESIS_PASS"),

    # --- portal ------------------------------------------------------------
    _read("portal.prepare", "portal", "Open, snapshot and map a portal form.", "approvals"),
    _read("portal.status", "portal", "Readiness of a staged portal fill.", "approvals"),
    _read("portal.evidence", "portal", "Field-by-field readback evidence.", "approvals"),
    _propose("portal.sink", "portal", "Stage a portal fill; save stays disabled.", "approvals",
             implemented=True, stage_action="UPDATE_ATTENDANCE_EXCUSED"),
    _propose("portal.stage_submit", "portal", "Stage a portal submission for approval.", "approvals",
             pending_day="Day 7", stage_action="SYNC_VERIFIED_GRADES"),

    # --- comms -------------------------------------------------------------
    _read("comms.whatsapp_cluster", "comms", "Cluster unread inbound messages.", "compliance"),
    _read("comms.family_inbox", "comms", "Deduplicated family inbox.", "compliance"),
    _propose("comms.email_draft", "comms", "Draft an email; never send it.", "approvals",
             pending_day="Day 2", stage_action="SEND_PARENT_NOTIFICATION"),
    _propose("comms.family_digest", "comms", "Stage the deduplicated family digest.", "compliance",
             pending_day="Day 3", stage_action="SEND_FAMILY_DIGEST"),

    # --- approvals & audit -------------------------------------------------
    _read("approvals.list", "approvals",
          "Pending approvals for the caller's school; no names or reasons.",
          "approvals", implemented=True,
          evidence=("source", "as_of", "row_count", "action_id")),
    _read("approvals.detail", "approvals",
          "One approval's status and safe payload metadata.",
          "approvals", implemented=True,
          evidence=("source", "as_of", "row_count", "action_id")),
    _read("audit.recent", "approvals",
          "Recent decisions, refusals and side effects by type and outcome.",
          "audit", implemented=True,
          evidence=("source", "as_of", "row_count", "timestamp")),

    # --- attendance --------------------------------------------------------
    _read("attendance.classify", "attendance", "Effective absence days and ladder stage.", "compliance", implemented=True),
    _read("attendance.scan", "attendance", "Cohort attendance scan.", "approvals"),
    _propose("attendance.stage_outreach", "attendance", "Stage the ladder notice batch.", "approvals",
             pending_day="Day 6", stage_action="SEND_PARENT_NOTIFICATION",
             evidence=("source", "as_of", "row_count", "action_id", "policy_pack_version")),

    # --- family digest (M10, Day 6) ----------------------------------------
    _read("family.digest_preview", "comms", "Deduplicated, scrubbed, curfew-aware family digest preview.", "chat"),
    _propose("family.digest_stage", "comms", "Stage one sibling-consolidated digest.", "approvals",
             pending_day="Day 6", stage_action="SEND_FAMILY_DIGEST",
             evidence=("source", "as_of", "row_count", "action_id", "policy_pack_version")),

    # --- timetable ---------------------------------------------------------
    _read("timetable.read", "timetable", "Read a class or teacher grid.", "timetable.self"),
    _read("timetable.self", "timetable", "The caller's own periods only.", "timetable.self"),
    _read("timetable.conflicts", "timetable", "Clashes and statutory-minute gaps.", "timetable.generate"),
    _read("timetable.coverage.summary", "timetable",
          "Classes with uncovered periods because a teacher is on leave.",
          "substitutes", implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _read("timetable.repair", "timetable",
          "Draft a disruption-repair plan; writes nothing.",
          "timetable.generate", implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _propose("timetable.generate", "timetable", "Stage a disruption-repair draft.", "timetable.generate",
             pending_day="Day 6",
             evidence=("source", "as_of", "row_count", "action_id")),

    # --- sports ------------------------------------------------------------
    _read("sports.houses", "sports", "Houses and balance.", "sports"),
    _read("sports.categories", "sports", "Age and gender categories.", "sports"),
    _read("sports.entries", "sports", "Entries with clearance state.", "sports",
          implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _propose("sports.team_sheet", "sports", "Stage a clearance-checked team sheet.", "sports",
             pending_day="Day 7",
             evidence=("source", "as_of", "row_count", "action_id")),

    # --- connectors --------------------------------------------------------
    _read("connector.gmail.search", "connectors", "Search the mailbox, PII-safe summaries.", "compliance", evidence=CONNECTOR_EVIDENCE),
    _read("connector.gmail.thread", "connectors", "Read one thread.", "compliance", evidence=CONNECTOR_EVIDENCE),
    _propose("connector.gmail.draft", "connectors",
             "Create a Gmail draft only; never sends.", "approvals",
             pending_day="Day 2", stage_action="SEND_PARENT_NOTIFICATION",
             evidence=CONNECTOR_EVIDENCE,
             notes="Draft-only, human-initiated behind the family:approve scope "
                   "(POST /api/v1/plugin/connectors/gmail/draft); never sends. "
                   "A human sends from Gmail, or an approved action sends via "
                   "mail_transport — the only sender."),
    _propose("connector.gmail.stage_send", "connectors", "Stage the approved send of a draft.", "approvals",
             pending_day="Day 2", stage_action="SEND_PARENT_NOTIFICATION", evidence=CONNECTOR_EVIDENCE),
    _propose("connector.outlook.draft", "connectors",
             "Reserve an Outlook draft; not connected yet, never sends.", "approvals",
             pending_day="Day 2",
             evidence=CONNECTOR_EVIDENCE,
             notes="Fail-closed seam, draft-only neighbours: no Outlook "
                   "toolkit/connector exists yet, so POST "
                   "/api/v1/plugin/connectors/outlook/draft returns a typed "
                   "503 OUTLOOK_NOT_CONNECTED behind family:approve and "
                   "never sends. Draft creation lands only when a real "
                   "draft-capable Outlook connector is registered; until "
                   "then Gmail draft + approved mail_transport are the "
                   "only email paths."),
    _read("connector.whatsapp.inbox", "connectors", "Normalised inbound WhatsApp events.", "compliance", evidence=CONNECTOR_EVIDENCE),
    _propose("connector.whatsapp.draft", "connectors", "Draft a WhatsApp template message.", "approvals",
             pending_day="Day 2", stage_action="SEND_PARENT_NOTIFICATION", evidence=CONNECTOR_EVIDENCE),
    _propose("connector.whatsapp.stage_send", "connectors", "Stage the approved template send.", "approvals",
             pending_day="Day 2", stage_action="SEND_PARENT_NOTIFICATION", evidence=CONNECTOR_EVIDENCE),
    _read("connector.calendar.events", "connectors", "Read calendar events.", "dashboard", evidence=CONNECTOR_EVIDENCE),
    _read("connector.drive.list", "connectors", "List Drive files.", "dashboard", evidence=CONNECTOR_EVIDENCE),
    _read("connector.drive.read", "connectors", "Read one Drive file.", "dashboard", evidence=CONNECTOR_EVIDENCE),
    _read("connector.health", "connectors", "Per-connector status and scopes.", "dashboard",
          evidence=("source", "as_of", "provider")),
    _read("connector.accounts", "connectors", "Connected accounts; token refs only.", "dashboard",
          evidence=("source", "as_of", "provider")),

    # --- voice -------------------------------------------------------------
    _read("voice.status", "voice", "Current voice session state.", "chat",
          evidence=("session_id", "provider", "as_of")),
    _read("voice.transcript", "voice", "Transcript of a session; no audio retained.", "chat", evidence=VOICE_EVIDENCE),
    _propose("voice.stage_request", "voice", "Turn a spoken request into a staged proposal.", "chat",
             pending_day="Day 8", stage_action="SEND_PARENT_NOTIFICATION", evidence=VOICE_EVIDENCE),
    _read("voice.call_assist", "voice", "Suggested answers during a call; no recording.", "chat",
          evidence=("session_id", "provider", "as_of")),

    # --- artifacts ---------------------------------------------------------
    _read("artifact.docx", "artifacts", "Render a DOCX from structured evidence.", "chat", evidence=ARTIFACT_EVIDENCE, implemented=True),
    _read("artifact.xlsx", "artifacts", "Render an XLSX from structured evidence.", "chat", evidence=ARTIFACT_EVIDENCE, implemented=True),
    _read("artifact.pptx", "artifacts", "Render a PPTX following the deck contract.", "chat", evidence=ARTIFACT_EVIDENCE, implemented=True),
    _read("artifact.pdf", "artifacts", "Render a PDF from structured evidence.", "chat", evidence=ARTIFACT_EVIDENCE, implemented=True),
    _read("artifacts.list", "artifacts",
          "List artifacts for the caller's school; metadata only.",
          "chat", implemented=True,
          evidence=("source", "as_of", "row_count", "artifact_id")),
    _read("artifacts.describe", "artifacts",
          "Describe one artifact's structure; never delivers the file.",
          "chat", implemented=True,
          evidence=("source", "as_of", "row_count", "artifact_id", "sha256",
                    "bytes")),

    # --- memory ------------------------------------------------------------
    # `memory.set` / `memory.delete` are user-initiated API actions on the
    # memory drawer, not agent tools: no non-authoritative preference is written
    # by a tool call.
    _read("memory.get", "memory", "Read one non-authoritative preference.",
          "chat", implemented=True, evidence=MEMORY_EVIDENCE),
    _read("memory.list", "memory", "List the caller's preferences.", "chat", evidence=MEMORY_EVIDENCE),

    # --- worklog / ROI -----------------------------------------------------
    _read("proactive.latest", "dashboard",
          "Latest scheduled scans and task proposals; read-only.",
          "dashboard", implemented=True,
          evidence=("source", "as_of", "row_count")),
    _read("roi.estimate", "worklog", "Hours returned by workflow; assumptions stated.", "dashboard", implemented=True),
    _read("worklog.summary", "worklog",
          "Runs, tool steps, approvals and artifacts in a window.",
          "dashboard", implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _read("roi.summary", "worklog",
          "Minutes returned by recorded workflow, by task unit.",
          "dashboard", implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),

    # --- dashboard ---------------------------------------------------------
    _read("overview.summary", "dashboard", "Work today, needs you, files, hours.", "chat"),
    _read("overview.infographics", "dashboard", "Series for the overview charts.", "chat"),
    _read("school.context", "dashboard",
          "Permission-scoped school orientation map.", "chat",
          implemented=True),
    _read("school.catalog", "dashboard",
          "Allowlisted governed views and safe fields for a novel read.",
          "chat", implemented=True),
    _read("school.query", "dashboard",
          "Declarative, tenant-scoped read over allowlisted school views.",
          "chat", implemented=True,
          evidence=("source", "as_of", "query_hash", "row_count")),
    _read("capability.list", "dashboard",
          "Permission-filtered tool catalogue.", "chat", implemented=True),
    _read("capability.describe", "dashboard",
          "Exact schemas for selected available tools.", "chat", implemented=True),
    _propose("comms.parent_plan", "comms",
             "Stage parent notifications for real risk cases; sends nothing.",
             "compliance", implemented=True,
             stage_action="SEND_PARENT_NOTIFICATION",
             evidence=("source", "as_of", "action_id", "student_id")),
    _read("comms.teams", "comms",
          "Teams channels, a scrubbed draft or a meeting brief; sends nothing.",
          "compliance", implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _read("comms.whatsapp", "comms",
          "Draft or summarize WhatsApp attendance messages; writes nothing.",
          "compliance", implemented=True,
          evidence=("source", "as_of", "row_count", "student_id")),
    _read("overview.brief", "dashboard", "The latest morning brief.", "chat",
          implemented=True,
          evidence=("source", "as_of", "row_count", "run_id")),
    _read("campaigns.preview", "comms",
          "Preview a circular cohort, skips, languages and curfew.",
          "executive", implemented=True,
          evidence=("source", "as_of", "row_count", "plan_version")),
)

TOOL_NAMES: frozenset[str] = frozenset(tool.name for tool in TOOLS)


def tools_for_service(service: str) -> tuple[ToolContract, ...]:
    return tuple(tool for tool in TOOLS if tool.service == service)


def tool(name: str) -> ToolContract:
    for contract in TOOLS:
        if contract.name == name:
            return contract
    raise KeyError(name)


def effects() -> dict[str, int]:
    counts = {effect: 0 for effect in TOOL_EFFECTS}
    for contract in TOOLS:
        counts[contract.effect] = counts.get(contract.effect, 0) + 1
    return counts


def validate_manifest(
    agent_tools: Optional[dict[str, object]] = None,
    permissions: Iterable[str] = (),
) -> list[str]:
    """Return every contract violation.  An empty list is the only pass."""
    problems: list[str] = []
    allowed_permissions = set(permissions) or set(auth_gibbon.ALL_PERMISSIONS)
    seen: set[str] = set()

    for contract in TOOLS:
        name = contract.name
        if name in seen:
            problems.append(f"duplicate tool name: {name}")
        seen.add(name)

        if "." not in name:
            problems.append(f"{name}: tool names are namespaced '<service>.<action>'")
        if contract.service not in SERVICE_KEYS:
            problems.append(f"{name}: unknown service {contract.service!r}")
        if contract.effect not in TOOL_EFFECTS:
            problems.append(f"{name}: effect {contract.effect!r} is not read/propose")
        if contract.permission not in allowed_permissions:
            problems.append(f"{name}: permission {contract.permission!r} is not registered")
        if not contract.evidence:
            problems.append(f"{name}: no evidence contract")
        unknown_keys = set(contract.evidence) - EVIDENCE_KEYS
        if unknown_keys:
            problems.append(f"{name}: evidence keys not in the vocabulary: {sorted(unknown_keys)}")
        final_segment = name.rsplit(".", 1)[-1].lower()
        if final_segment in FORBIDDEN_ACTIONS:
            problems.append(
                f"{name}: final segment {final_segment!r} is a direct action, not a proposal"
            )
        if contract.effect == "propose":
            if contract.stage_action and contract.stage_action not in STAGE_ACTIONS:
                problems.append(f"{name}: unknown stage action {contract.stage_action!r}")
            if not contract.stage_action and not contract.pending_day:
                problems.append(f"{name}: propose tool must name a stage action or its day")
        elif contract.stage_action:
            problems.append(f"{name}: read tool must not stage an action")

    for service in SERVICES:
        if not tools_for_service(service.key):
            problems.append(f"service {service.key!r} has no tool entry")

    if agent_tools is not None:
        for name, spec in agent_tools.items():
            contract = next((c for c in TOOLS if c.name == name), None)
            if contract is None:
                problems.append(f"agent tool {name!r} has no Alan manifest entry")
                continue
            spec_permission = getattr(spec, "permission", None)
            spec_effect = getattr(spec, "effect", None)
            if spec_permission and spec_permission != contract.permission:
                problems.append(
                    f"{name}: permission drift (agent={spec_permission}, alan={contract.permission})"
                )
            if spec_effect and spec_effect != contract.effect:
                problems.append(
                    f"{name}: effect drift (agent={spec_effect}, alan={contract.effect})"
                )
        implemented = {c.name for c in TOOLS if c.implemented}
        for name in implemented - set(agent_tools):
            problems.append(f"{name}: marked implemented but absent from agent/tools.py")
        for name in set(agent_tools) - implemented:
            problems.append(f"{name}: exists in agent/tools.py but is not marked implemented")

    return problems


def summary() -> dict[str, object]:
    return {
        "services": len(SERVICES),
        "tools": len(TOOLS),
        "implemented": sum(1 for contract in TOOLS if contract.implemented),
        "effects": effects(),
        "per_service": {
            service.key: len(tools_for_service(service.key)) for service in SERVICES
        },
    }


__all__ = [
    "ARTIFACT_EVIDENCE",
    "CONNECTOR_EVIDENCE",
    "EVIDENCE_KEYS",
    "FORBIDDEN_ACTIONS",
    "MEMORY_EVIDENCE",
    "PROPOSE_EVIDENCE",
    "READ_EVIDENCE",
    "SERVICES",
    "SERVICE_KEYS",
    "STAGE_ACTIONS",
    "TOOL_EFFECTS",
    "TOOL_NAMES",
    "TOOLS",
    "ToolContract",
    "VOICE_EVIDENCE",
    "effects",
    "summary",
    "tool",
    "tools_for_service",
    "validate_manifest",
]

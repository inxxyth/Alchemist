"""Shared vocabulary for the Alan layer.

One place for statuses, permissions, roles, event names, limits and file
locations so the schema, the API and the plugin cannot drift apart.  Values
that already exist elsewhere are imported, never re-typed: the audit event
names come from ``audit_log`` and the table list from ``alan.ddl``.
"""

from __future__ import annotations

import os

import audit_log

from .ddl import ALAN_TABLES

ALAN_VERSION = "0.2.0-day2"

# --- permissions -----------------------------------------------------------
# Additive to ``auth_gibbon.ALL_PERMISSIONS``.  ``timetable.generate`` is a
# separate permission on purpose: it must not be inherited by a teacher.
PERMISSION_CHAT = "chat"
PERMISSION_COMPLIANCE = "compliance"
PERMISSION_FRONT_OFFICE = "front_office"
PERMISSION_TIMETABLE_GENERATE = "timetable.generate"
PERMISSION_TIMETABLE_SELF = "timetable.self"
PERMISSION_SPORTS = "sports"
# Day 11: template management is a school-wide settings action, not a chat
# action.  It is a separate permission so a teacher cannot change the contract
# every artifact is rendered under.
PERMISSION_TEMPLATES = "templates.manage"
# Day 12: circular campaigns stage one approval for a whole cohort.  The
# composer is a leadership action (PLAN §3.3), not a chat action.
PERMISSION_CAMPAIGNS = "campaigns.manage"

ALAN_PERMISSIONS: tuple[str, ...] = (
    PERMISSION_CHAT,
    PERMISSION_FRONT_OFFICE,
    PERMISSION_TIMETABLE_GENERATE,
    PERMISSION_TIMETABLE_SELF,
    PERMISSION_SPORTS,
    PERMISSION_TEMPLATES,
    PERMISSION_CAMPAIGNS,
)

# --- roles -----------------------------------------------------------------
ALAN_ROLES: tuple[str, ...] = (
    "headmaster",
    "vice_principal",
    "front_office",
    "pe_teacher",
    "guest",
)

# Only these roles may generate a timetable (PLAN.md §8.1).
TIMETABLE_GENERATE_ROLES: frozenset[str] = frozenset(
    {"headmaster", "principal", "vice_principal", "admin"}
)

# --- audit events ----------------------------------------------------------
EVENT_CHAT = "chat_event"
EVENT_ARTIFACT = "artifact_event"
EVENT_MEMORY = "memory_event"
EVENT_VOICE = audit_log.EVENT_VOICE

# The names must be registered in ``audit_log.EVENT_TYPES`` or ``record()``
# refuses the row.  This is an explicit check, not an ``assert``: assertions
# disappear under ``python -O`` and a silently unregistered event would only
# surface as a swallowed audit failure at runtime.
for _event_name in (EVENT_CHAT, EVENT_ARTIFACT, EVENT_MEMORY, EVENT_VOICE):
    if _event_name not in audit_log.EVENT_TYPES:
        raise RuntimeError(
            f"audit event {_event_name!r} is not registered in audit_log.EVENT_TYPES"
        )
del _event_name

# --- chat ------------------------------------------------------------------
THREAD_STATUSES: tuple[str, ...] = ("ACTIVE", "ARCHIVED", "CLOSED")
MESSAGE_ROLES: tuple[str, ...] = ("user", "assistant", "system", "tool")
THREAD_TITLE_MAX = 200

# --- artifacts -------------------------------------------------------------
ARTIFACT_KINDS: tuple[str, ...] = ("DOCX", "XLSX", "PPTX", "PDF")
ARTIFACT_MIME: dict[str, str] = {
    "DOCX": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "PPTX": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "PDF": "application/pdf",
}
ARTIFACT_LIBRARY: dict[str, str] = {
    "DOCX": "python-docx",
    "XLSX": "openpyxl",
    "PPTX": "python-pptx",
    "PDF": "reportlab+pypdf",
}
ARTIFACT_MAX_BYTES = 25 * 1024 * 1024
ARTIFACT_MAX_PAGES = 60
ARTIFACT_MAX_SLIDES = 40
ARTIFACT_STATUSES: tuple[str, ...] = ("READY", "FAILED", "EXPIRED")

# Evidence and spike output.  Never inside ``web/`` or ``scratch/``.
EVIDENCE_ROOT = os.environ.get("MSOE_ALAN_EVIDENCE_DIR", "evidence/alan")
TEMPLATE_DIR = os.environ.get("MSOE_ALAN_TEMPLATE_DIR", "templates/artifacts")
TEMPLATE_FILES: dict[str, str] = {
    "DOCX": "DOC-TEMPLATE.md",
    "XLSX": "XLSX-TEMPLATE.md",
    "PPTX": "PPT-TEMPLATE.md",
    "PDF": "PDF-TEMPLATE.md",
}

# --- memory ----------------------------------------------------------------
MEMORY_SCOPES: tuple[str, ...] = ("user", "school", "workflow")
MEMORY_SOURCES: tuple[str, ...] = ("explicit", "inferred", "system")

# --- connectors ------------------------------------------------------------
CONNECTOR_IDS: tuple[str, ...] = (
    "gmail",
    "m365",
    "teams",
    "whatsapp",
    "calendar",
    "drive",
)

#: Day 16: the per-person connectors a staff member can connect.  Teams is
#: separate from Microsoft 365 mail on purpose — consent can exist for one and
#: not the other (CONNECTORS-VOICE.md §5.4).
PERSONAL_CONNECTORS: tuple[str, ...] = ("gmail", "calendar", "teams")

#: Scopes for connectors that are not in ``connectors.connector_registry()``.
#: Teams lives in ``alan.teams`` to keep its Composio toolkit separate; keeping
#: the scope list here lets the account store read it without an import cycle.
#: This is the local account record only (Composio session grants are
#: external), so it mirrors the Teams READ surface exactly — the same scopes
#: as ``alan.teams.TEAMS_READ_SCOPES``.  The send scope lives only in
#: ``alan.teams.TEAMS_SEND_SCOPES``, exercised solely by the approved-dispatch
#: send helper, and is never recorded here.
CONNECTOR_SCOPES: dict[str, tuple[str, ...]] = {
    "teams": ("ChannelMessage.Read.All", "Team.ReadBasic.All"),
}
CONNECTOR_ACCOUNT_STATUSES: tuple[str, ...] = ("ACTIVE", "EXPIRED", "REVOKED", "ERROR")
CONNECTOR_DIRECTIONS: tuple[str, ...] = ("inbound", "outbound")

# Env var *names* only — a connector token is never read here, never logged.
# Gmail and Calendar are read/draft through Composio, so the "credential" is a
# Composio session, not a Google token. A direct sandbox token is not read by
# any code path and would not make either connector live.
CONNECTOR_SECRET_ENVS: dict[str, str] = {
    "gmail": "COMPOSIO_API_KEY",
    "m365": "MSOE_M365_TENANT_TOKEN",
    "teams": "COMPOSIO_API_KEY",
    "whatsapp": "MSOE_WHATSAPP_APP_SECRET",
    "calendar": "COMPOSIO_API_KEY",
    "drive": "MSOE_DRIVE_SANDBOX_TOKEN",
}

# --- voice -----------------------------------------------------------------
VOICE_MODES: tuple[str, ...] = ("push_to_talk", "hands_free", "call_assist", "phone")
VOICE_STATUSES: tuple[str, ...] = ("ACTIVE", "ENDED", "FAILED")
# The UI contract: the plugin renders exactly these labels.
VOICE_STATES: tuple[str, ...] = ("IDLE", "LISTENING", "THINKING", "SPEAKING", "MUTED")
VOICE_LOCAL_STACK_ENV = "MSOE_VOICE_LIVEKIT_URL"
# Day 19: the self-hosted STT/TTS inputs. The fixture path never reads a
# cloud key; these env names are what a sovereign deployment still needs.
VOICE_STT_MODEL_ENV = "MSOE_VOICE_STT_MODEL"
VOICE_TTS_VOICE_ENV = "MSOE_VOICE_TTS_VOICE"
VOICE_WAKE_MODEL_ENV = "MSOE_VOICE_WAKE_MODEL"
# Day 19/20: the modes this build can run. Phone stays out of the 25-day slice.
VOICE_ACTIVE_MODES: tuple[str, ...] = ("push_to_talk", "hands_free", "call_assist")
VOICE_FIXTURE_PROVIDER = "fixture-stt"
VOICE_TTS_FALLBACK = "browser-speech-synthesis"
VOICE_MAX_AUDIO_BYTES = 256 * 1024
VOICE_MAX_TRANSCRIPT_CHARS = 2000
VOICE_MAX_TURNS = 20
VOICE_CONSENT_VERSION = "2026-11-23"
# Day 21: the voice turn carries an explicit locale.  It is stored on the turn
# JSON (no DDL) so the transcript keeps the language it was spoken in.
VOICE_LOCALES: tuple[str, ...] = ("en", "ar")

# --- tools -----------------------------------------------------------------
TOOL_EFFECTS: tuple[str, ...] = ("read", "propose")
FORBIDDEN_EFFECT = "write"

__all__ = [name for name in dir() if name.isupper()]

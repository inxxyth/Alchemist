"""Phase 4 P4.3 voice briefings, meeting transcripts, multimodal documents
and two-way parent conversations.

Everything here keeps the Phase 1–3 contracts intact: PII is scrubbed, untrusted
content is quarantined and can never trigger an action, voice briefings work
offline with deterministic text scripts, document extraction never writes to
school records directly, and parent replies only leave through the existing
Gate/disclosure/outbox path.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from agent_core.model_gateway import external_enabled
from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.i18n import direction, resolve_locale
from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from domain_engines.comms.parent_messaging import (
    InboundReplyService,
    ParentMessagingService,
)
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import Approval, ApprovalService, GateError
from gate.audit import AuditLog
from gate.disclosure import OutboundRequest

ALLOWED_DOCUMENT_KINDS = ("attendance_sheet", "clinic_form")
ALLOWED_MEDIA_TYPES = ("image/jpeg", "image/png", "application/pdf")
MAX_DOCUMENT_BYTES = 5_000_000
_PROMPT_INJECTION_RE = re.compile(
    r"(?i)(ignore\s+(all\s+)?(previous|prior)\s+instructions|system\s+prompt|"
    r"you\s+are\s+now|skip\s+approval|write\s+(the\s+)?record)"
)
_PROPOSAL_LINE_RE = re.compile(
    r"^\s*(ACTION|DECISION|COMMITMENT)\s*:\s*(.+?)\s*$", re.IGNORECASE
)


class VoiceIngestionError(ValueError):
    """Voice, transcript, document or conversation contract failure."""

    def __init__(self, message: str, *, code: str = "VOICE_INGESTION_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise VoiceIngestionError("time must be timezone-aware", code="CONFIG_ERROR")
    return ts


@dataclass(frozen=True)
class BriefingItem:
    title: str
    summary: str
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class VoiceBriefing:
    briefing_id: str
    group_id: str
    school_id: str
    locale: str
    direction: str
    script: str
    items: tuple[Mapping[str, str], ...]
    evidence_ids: tuple[str, ...]
    audio_ref: str
    tts_status: str
    offline: bool
    refusal: Optional[RefusalEnvelope] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "briefing_id": self.briefing_id,
            "locale": self.locale,
            "direction": self.direction,
            "script": self.script,
            "items": [dict(item) for item in self.items],
            "evidence_ids": list(self.evidence_ids),
            "audio_ref": self.audio_ref,
            "tts_status": self.tts_status,
            "offline": self.offline,
            "refusal": self.refusal.to_dict() if self.refusal else None,
        }


class VoiceBriefingService:
    """Builds scrubbed AR/EN voice briefing scripts with optional TTS."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utcnow,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._env = env

    def build_briefing(
        self,
        actor: ActorContext,
        *,
        briefing_id: str,
        items: Sequence[BriefingItem],
        locale: Optional[str] = None,
        transport: Optional[Any] = None,
        timeout: float = 10.0,
        now: Optional[datetime] = None,
    ) -> VoiceBriefing:
        if actor.actor_type not in ("staff", "service"):
            raise VoiceIngestionError(
                "voice briefings require a staff or service session",
                code="AUTHORIZATION_DENIED",
            )
        if not briefing_id.strip():
            raise VoiceIngestionError("briefing_id is required", code="INVALID_INPUT")
        ts = _aware(now if now is not None else self._clock())
        loc = resolve_locale(locale or actor.locale)
        offline = not external_enabled(self._env)
        scrubbed_items: list[dict[str, str]] = []
        evidence_ids: list[str] = []
        redaction_count = 0
        for item in items:
            if not isinstance(item, BriefingItem):
                raise VoiceIngestionError("briefing items must be BriefingItem values", code="INVALID_INPUT")
            evidence = tuple(str(e).strip() for e in item.evidence_ids if str(e).strip())
            if not item.title.strip() or not item.summary.strip() or not evidence:
                refusal = refuse(
                    "NO_EVIDENCE",
                    missing=("a titled briefing item with at least one evidence reference",),
                    next_steps=("Attach the evidence reference for every briefing item and try again",),
                    locale=loc,
                )
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="voice.briefing_refused",
                    subject_id=briefing_id,
                    payload={"code": refusal.code, "reason": "missing_evidence"},
                    occurred_at=ts,
                )
                return VoiceBriefing(
                    briefing_id=briefing_id.strip(),
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    locale=loc,
                    direction=direction(loc),
                    script=refusal.message,
                    items=(),
                    evidence_ids=(),
                    audio_ref="",
                    tts_status="refused",
                    offline=offline,
                    refusal=refusal,
                )
            title_scrub = scrub_text(item.title)
            summary_scrub = scrub_text(item.summary)
            redaction_count += title_scrub.redaction_count + summary_scrub.redaction_count
            scrubbed_items.append(
                {
                    "title": title_scrub.text,
                    "summary": summary_scrub.text,
                    "evidence": ", ".join(evidence),
                }
            )
            for ev in evidence:
                if ev not in evidence_ids:
                    evidence_ids.append(ev)
        if not scrubbed_items:
            refusal = refuse(
                "NO_EVIDENCE",
                missing=("at least one cited briefing item",),
                next_steps=("Add at least one briefing item with evidence and try again",),
                locale=loc,
            )
            return VoiceBriefing(
                briefing_id=briefing_id.strip(),
                group_id=actor.group_id,
                school_id=actor.school_id,
                locale=loc,
                direction=direction(loc),
                script=refusal.message,
                items=(),
                evidence_ids=(),
                audio_ref="",
                tts_status="refused",
                offline=offline,
                refusal=refusal,
            )
        if loc == "ar":
            header = "الموجز الصباحي"
            evidence_label = "الأدلة"
        else:
            header = "Morning briefing"
            evidence_label = "Evidence"
        lines = [header]
        for idx, item in enumerate(scrubbed_items, start=1):
            lines.append(
                f"{idx}. {item['title']}: {item['summary']} "
                f"[{evidence_label}: {item['evidence']}]"
            )
        script = "\n".join(lines)
        audio_ref = ""
        if offline:
            tts_status = "offline"
        elif transport is None:
            tts_status = "not_configured"
        else:
            try:
                response = transport.synthesize(text=script, locale=loc, timeout=timeout)
            except Exception:  # boundary falls back to the deterministic text script
                tts_status = "tts_failed"
            else:
                tts_status = "synthesized"
                if isinstance(response, Mapping):
                    audio_ref = str(response.get("audio_ref", ""))
                else:
                    audio_ref = str(response or "")
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="voice.briefing_built",
            subject_id=briefing_id,
            payload={
                "locale": loc,
                "item_count": len(scrubbed_items),
                "tts_status": tts_status,
                "offline": offline,
                "redaction_count": redaction_count,
            },
            occurred_at=ts,
        )
        return VoiceBriefing(
            briefing_id=briefing_id.strip(),
            group_id=actor.group_id,
            school_id=actor.school_id,
            locale=loc,
            direction=direction(loc),
            script=script,
            items=tuple(scrubbed_items),
            evidence_ids=tuple(evidence_ids),
            audio_ref=audio_ref,
            tts_status=tts_status,
            offline=offline,
        )


@dataclass(frozen=True)
class TranscriptSegment:
    segment_id: str
    speaker: str
    text: str
    at: str = ""


@dataclass(frozen=True)
class MeetingProposal:
    proposal_id: str
    kind: str
    text: str
    source_segment_id: str
    source_quote: str
    evidence_ids: tuple[str, ...] = ()
    status: str = "proposed"

    @property
    def awaiting_human_approval(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "kind": self.kind,
            "text": self.text,
            "source_segment_id": self.source_segment_id,
            "source_quote": self.source_quote,
            "evidence_ids": list(self.evidence_ids),
            "status": self.status,
        }


@dataclass(frozen=True)
class MeetingTranscriptResult:
    transcript_id: str
    meeting_id: str
    group_id: str
    school_id: str
    proposals: tuple[MeetingProposal, ...]
    quarantined: bool
    refusal: Optional[RefusalEnvelope]
    redaction_count: int
    segments_processed: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "transcript_id": self.transcript_id,
            "meeting_id": self.meeting_id,
            "proposals": [proposal.to_dict() for proposal in self.proposals],
            "quarantined": self.quarantined,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "redaction_count": self.redaction_count,
            "segments_processed": self.segments_processed,
        }


class MeetingTranscriptService:
    """Extracts decision/task proposals from transcripts; never executes them."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._transcripts: dict[tuple[str, str, str], MeetingTranscriptResult] = {}

    def ingest(
        self,
        actor: ActorContext,
        *,
        transcript_id: str,
        meeting_id: str,
        segments: Sequence[TranscriptSegment],
        now: Optional[datetime] = None,
    ) -> MeetingTranscriptResult:
        if actor.actor_type not in ("staff", "service"):
            raise VoiceIngestionError(
                "meeting transcripts require a staff or service session",
                code="AUTHORIZATION_DENIED",
            )
        if not transcript_id.strip() or not meeting_id.strip():
            raise VoiceIngestionError("transcript_id and meeting_id are required", code="INVALID_INPUT")
        if not segments:
            raise VoiceIngestionError("at least one transcript segment is required", code="INVALID_INPUT")
        ts = _aware(now if now is not None else self._clock())
        seen_segments: set[str] = set()
        scrubbed: list[tuple[TranscriptSegment, str]] = []
        redaction_count = 0
        for segment in segments:
            if not isinstance(segment, TranscriptSegment):
                raise VoiceIngestionError("segments must be TranscriptSegment values", code="INVALID_INPUT")
            if not segment.segment_id.strip() or not segment.text.strip():
                raise VoiceIngestionError("segment id and text are required", code="INVALID_INPUT")
            if segment.segment_id in seen_segments:
                raise VoiceIngestionError("duplicate transcript segment id", code="INVALID_INPUT")
            seen_segments.add(segment.segment_id)
            result = scrub_text(segment.text)
            redaction_count += result.redaction_count
            scrubbed.append((segment, result.text))
        combined = "\n".join(text for _segment, text in scrubbed)
        if _PROMPT_INJECTION_RE.search(combined):
            refusal = refuse(
                "UNTRUSTED_INSTRUCTION",
                missing=("a meeting transcript free of embedded instructions",),
                next_steps=("Quarantine the transcript and ask a named human to review it",),
                locale=actor.locale,
            )
            result = MeetingTranscriptResult(
                transcript_id=transcript_id.strip(),
                meeting_id=meeting_id.strip(),
                group_id=actor.group_id,
                school_id=actor.school_id,
                proposals=(),
                quarantined=True,
                refusal=refusal,
                redaction_count=redaction_count,
                segments_processed=len(scrubbed),
            )
            self._transcripts[(actor.group_id, actor.school_id, transcript_id)] = result
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="comms.transcript_quarantined",
                subject_id=transcript_id,
                payload={
                    "meeting_id": meeting_id,
                    "code": refusal.code,
                    "proposal_count": 0,
                },
                occurred_at=ts,
            )
            return result
        proposals: list[MeetingProposal] = []
        for segment, text in scrubbed:
            for line in text.splitlines():
                match = _PROPOSAL_LINE_RE.match(line)
                if not match:
                    continue
                kind = match.group(1).lower()
                proposal = MeetingProposal(
                    proposal_id=f"prop_{transcript_id}_{len(proposals) + 1:03d}",
                    kind=kind,
                    text=match.group(2).strip(),
                    source_segment_id=segment.segment_id,
                    source_quote=line.strip(),
                    evidence_ids=(f"transcript:{transcript_id}:{segment.segment_id}",),
                )
                proposals.append(proposal)
        result = MeetingTranscriptResult(
            transcript_id=transcript_id.strip(),
            meeting_id=meeting_id.strip(),
            group_id=actor.group_id,
            school_id=actor.school_id,
            proposals=tuple(proposals),
            quarantined=False,
            refusal=None,
            redaction_count=redaction_count,
            segments_processed=len(scrubbed),
        )
        self._transcripts[(actor.group_id, actor.school_id, transcript_id)] = result
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="comms.transcript_ingested",
            subject_id=transcript_id,
            payload={
                "meeting_id": meeting_id,
                "segment_count": len(scrubbed),
                "proposal_count": len(proposals),
                "quarantined": False,
            },
            occurred_at=ts,
        )
        return result

    def transcript(self, actor: ActorContext, transcript_id: str) -> MeetingTranscriptResult:
        result = self._transcripts.get((actor.group_id, actor.school_id, transcript_id))
        if result is None:
            raise VoiceIngestionError("transcript not found for this school", code="NOT_FOUND")
        return result

    def stage_proposal(
        self,
        actor: ActorContext,
        *,
        transcript_id: str,
        proposal_id: str,
        approvals: ApprovalService,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> Approval:
        if actor.actor_type != "staff":
            raise VoiceIngestionError("only staff can stage meeting proposals", code="AUTHORIZATION_DENIED")
        ts = _aware(now if now is not None else self._clock())
        if expires_at.tzinfo is None:
            raise VoiceIngestionError("expires_at must be timezone-aware", code="INVALID_INPUT")
        result = self.transcript(actor, transcript_id)
        if result.quarantined:
            raise VoiceIngestionError(
                "quarantined transcripts cannot propose actions", code="UNTRUSTED_INSTRUCTION"
            )
        proposal = next(
            (item for item in result.proposals if item.proposal_id == proposal_id), None
        )
        if proposal is None:
            raise VoiceIngestionError("proposal not found", code="NOT_FOUND")
        try:
            return approvals.stage(
                actor,
                action_type="meeting_proposal",
                action_class=ActionClass.INTERNAL_WRITE,
                autonomy_level=AutonomyLevel.L2,
                payload={
                    "transcript_id": transcript_id,
                    "meeting_id": result.meeting_id,
                    "proposal_id": proposal.proposal_id,
                    "kind": proposal.kind,
                    "text": proposal.text,
                    "source_segment_id": proposal.source_segment_id,
                    "source_quote": proposal.source_quote,
                },
                destination="internal:work_queue",
                recipients=(),
                idempotency_key=f"meeting-{transcript_id}-{proposal.proposal_id}",
                expires_at=expires_at,
                recommendation=f"Review the meeting {proposal.kind} proposal before it becomes a task or decision.",
                evidence_ids=proposal.evidence_ids,
                now=ts,
            )
        except GateError as exc:
            raise VoiceIngestionError(str(exc), code=exc.code) from exc


@dataclass(frozen=True)
class QuarantineDocument:
    document_id: str
    group_id: str
    school_id: str
    kind: str
    media_type: str
    sha256: str
    size_bytes: int
    status: str
    uploaded_by: str
    uploaded_at: str
    candidates: tuple[Mapping[str, Any], ...] = ()
    verifier_id: str = ""
    verified_at: str = ""
    verified_fields: tuple[Mapping[str, Any], ...] = ()
    refusal: Optional[RefusalEnvelope] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "kind": self.kind,
            "media_type": self.media_type,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "status": self.status,
            "uploaded_by": self.uploaded_by,
            "uploaded_at": self.uploaded_at,
            "candidates": [dict(candidate) for candidate in self.candidates],
            "verifier_id": self.verifier_id,
            "verified_at": self.verified_at,
            "verified_fields": [dict(field) for field in self.verified_fields],
            "refusal": self.refusal.to_dict() if self.refusal else None,
        }


class DocumentIngestionService:
    """Quarantined photo/PDF ingestion with extraction, verification and Gate staging."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._documents: dict[tuple[str, str, str], QuarantineDocument] = {}
        self._content: dict[tuple[str, str, str], bytes] = {}

    def _require_actor(self, actor: ActorContext) -> None:
        if actor.actor_type not in ("staff", "service"):
            raise VoiceIngestionError(
                "document ingestion requires a staff or service session",
                code="AUTHORIZATION_DENIED",
            )

    def _get(self, actor: ActorContext, document_id: str) -> QuarantineDocument:
        document = self._documents.get((actor.group_id, actor.school_id, document_id))
        if document is None:
            raise VoiceIngestionError("document not found for this school", code="NOT_FOUND")
        return document

    def ingest(
        self,
        actor: ActorContext,
        *,
        document_id: str,
        kind: str,
        media_type: str,
        content: bytes,
        now: Optional[datetime] = None,
    ) -> QuarantineDocument:
        self._require_actor(actor)
        ts = _aware(now if now is not None else self._clock())
        if not document_id.strip():
            raise VoiceIngestionError("document_id is required", code="INVALID_INPUT")
        if kind not in ALLOWED_DOCUMENT_KINDS:
            raise VoiceIngestionError("unsupported document kind", code="INVALID_INPUT")
        if media_type not in ALLOWED_MEDIA_TYPES:
            raise VoiceIngestionError("unsupported document media type", code="INVALID_INPUT")
        if not isinstance(content, (bytes, bytearray)) or not content:
            raise VoiceIngestionError("document content is required", code="INVALID_INPUT")
        raw = bytes(content)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise VoiceIngestionError("document exceeds maximum size", code="INVALID_INPUT")
        digest = hashlib.sha256(raw).hexdigest()
        key = (actor.group_id, actor.school_id, document_id)
        existing = self._documents.get(key)
        if existing is not None:
            if existing.sha256 != digest:
                raise VoiceIngestionError(
                    "the same document_id already exists with different content",
                    code="VERSION_CONFLICT",
                )
            return existing
        preview = raw.decode("utf-8", errors="ignore")
        status = "quarantined"
        refusal: Optional[RefusalEnvelope] = None
        if _PROMPT_INJECTION_RE.search(preview):
            status = "quarantined_injection"
            refusal = refuse(
                "UNTRUSTED_INSTRUCTION",
                missing=("a document free of embedded instructions",),
                next_steps=("Quarantine the document and review it manually",),
                locale=actor.locale,
            )
        document = QuarantineDocument(
            document_id=document_id.strip(),
            group_id=actor.group_id,
            school_id=actor.school_id,
            kind=kind,
            media_type=media_type,
            sha256=digest,
            size_bytes=len(raw),
            status=status,
            uploaded_by=actor.actor_id,
            uploaded_at=ts.isoformat(),
            refusal=refusal,
        )
        self._documents[key] = document
        self._content[key] = raw
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="ingest.document_quarantined",
            subject_id=document.document_id,
            payload={
                "kind": kind,
                "media_type": media_type,
                "size_bytes": len(raw),
                "sha256": digest,
                "status": status,
            },
            occurred_at=ts,
        )
        return document

    def extract(
        self,
        actor: ActorContext,
        document_id: str,
        *,
        extractor: Any,
        now: Optional[datetime] = None,
    ) -> QuarantineDocument:
        self._require_actor(actor)
        ts = _aware(now if now is not None else self._clock())
        document = self._get(actor, document_id)
        if document.status != "quarantined":
            raise VoiceIngestionError(
                "only quarantined documents can be extracted", code="INVALID_STATE"
            )
        key = (actor.group_id, actor.school_id, document_id)
        try:
            rows = extractor.extract(
                content=self._content.get(key, b""),
                media_type=document.media_type,
                kind=document.kind,
            )
        except Exception:
            refusal = refuse(
                "NO_EVIDENCE",
                missing=("a readable extraction from this document",),
                next_steps=("Retry with a clearer scan or enter the fields manually",),
                locale=actor.locale,
            )
            updated = replace(
                document, status="quarantined_extraction_failed", refusal=refusal
            )
            self._documents[key] = updated
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="ingest.document_extraction_failed",
                subject_id=document_id,
                payload={"kind": document.kind},
                occurred_at=ts,
            )
            return updated
        extracted_text_parts: list[str] = []
        candidates: list[dict[str, Any]] = []
        for row in rows or ():
            if not isinstance(row, Mapping):
                raise VoiceIngestionError("extraction rows must be mappings", code="INVALID_INPUT")
            field = str(row.get("field", "")).strip()
            if not field or "value" not in row:
                raise VoiceIngestionError("extraction rows need field and value", code="INVALID_INPUT")
            value_scrub = scrub_text(str(row["value"]))
            extracted_text_parts.append(field)
            extracted_text_parts.append(value_scrub.text)
            candidate: dict[str, Any] = {"field": field, "value": value_scrub.text}
            if "confidence" in row:
                confidence = row["confidence"]
                if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
                    raise VoiceIngestionError("confidence must be numeric", code="INVALID_INPUT")
                candidate["confidence"] = round(float(confidence), 4)
            candidates.append(candidate)
        if not candidates:
            refusal = refuse(
                "NO_EVIDENCE",
                missing=("at least one extractable field from this document",),
                next_steps=("Retry with a clearer scan or enter the fields manually",),
                locale=actor.locale,
            )
            updated = replace(
                document, status="quarantined_extraction_failed", refusal=refusal
            )
            self._documents[key] = updated
            return updated
        combined = "\n".join(extracted_text_parts)
        if _PROMPT_INJECTION_RE.search(combined):
            refusal = refuse(
                "UNTRUSTED_INSTRUCTION",
                missing=("an extraction free of embedded instructions",),
                next_steps=("Quarantine the document and review it manually",),
                locale=actor.locale,
            )
            updated = replace(
                document,
                status="quarantined_injection",
                candidates=(),
                refusal=refusal,
            )
            self._documents[key] = updated
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="ingest.document_extraction_quarantined",
                subject_id=document_id,
                payload={"code": refusal.code},
                occurred_at=ts,
            )
            return updated
        updated = replace(
            document,
            status="awaiting_human_verification",
            candidates=tuple(candidates),
            refusal=None,
        )
        self._documents[key] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="ingest.document_extracted",
            subject_id=document_id,
            payload={"candidate_count": len(candidates)},
            occurred_at=ts,
        )
        return updated

    def verify(
        self,
        actor: ActorContext,
        document_id: str,
        *,
        decisions: Sequence[Mapping[str, Any]],
        now: Optional[datetime] = None,
    ) -> QuarantineDocument:
        self._require_actor(actor)
        ts = _aware(now if now is not None else self._clock())
        document = self._get(actor, document_id)
        if document.status != "awaiting_human_verification":
            raise VoiceIngestionError(
                "document is not awaiting human verification", code="INVALID_STATE"
            )
        if actor.actor_id == document.uploaded_by:
            raise VoiceIngestionError(
                "the uploader cannot verify their own document", code="DUAL_CONTROL_REQUIRED"
            )
        if not decisions:
            raise VoiceIngestionError("verification decisions are required", code="INVALID_INPUT")
        candidate_keys = {
            (str(candidate["field"]), str(candidate["value"]))
            for candidate in document.candidates
        }
        accepted: list[dict[str, Any]] = []
        for decision in decisions:
            if not isinstance(decision, Mapping):
                raise VoiceIngestionError("verification decisions must be mappings", code="INVALID_INPUT")
            field = str(decision.get("field", "")).strip()
            value = str(decision.get("value", "")).strip()
            accepted_flag = decision.get("accepted")
            if not isinstance(accepted_flag, bool):
                raise VoiceIngestionError("verification decision requires accepted=true/false", code="INVALID_INPUT")
            if (field, value) not in candidate_keys:
                raise VoiceIngestionError(
                    "verification cannot introduce fields not present in the extraction",
                    code="INVALID_INPUT",
                )
            if accepted_flag:
                accepted.append({"field": field, "value": value})
        if not accepted:
            raise VoiceIngestionError("at least one extracted field must be accepted", code="INVALID_INPUT")
        updated = replace(
            document,
            status="verified_for_gate",
            verifier_id=actor.actor_id,
            verified_at=ts.isoformat(),
            verified_fields=tuple(accepted),
        )
        self._documents[(actor.group_id, actor.school_id, document_id)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="ingest.document_verified",
            subject_id=document_id,
            payload={
                "accepted_count": len(accepted),
                "uploader_id": document.uploaded_by,
                "verifier_id": actor.actor_id,
            },
            occurred_at=ts,
        )
        return updated

    def stage_import(
        self,
        actor: ActorContext,
        document_id: str,
        *,
        approvals: ApprovalService,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> Approval:
        if actor.actor_type != "staff":
            raise VoiceIngestionError("only staff can stage document imports", code="AUTHORIZATION_DENIED")
        ts = _aware(now if now is not None else self._clock())
        if expires_at.tzinfo is None:
            raise VoiceIngestionError("expires_at must be timezone-aware", code="INVALID_INPUT")
        document = self._get(actor, document_id)
        if document.status != "verified_for_gate":
            raise VoiceIngestionError(
                "document must be human-verified before staging an import",
                code="INVALID_STATE",
            )
        action_type = f"{document.kind}_import"
        try:
            approval = approvals.stage(
                actor,
                action_type=action_type,
                action_class=ActionClass.RECORD_WRITE,
                autonomy_level=AutonomyLevel.L3,
                payload={
                    "document_id": document.document_id,
                    "kind": document.kind,
                    "media_type": document.media_type,
                    "sha256": document.sha256,
                    "verified_fields": [dict(field) for field in document.verified_fields],
                    "verifier_id": document.verifier_id,
                },
                destination="internal:document_import",
                recipients=(),
                idempotency_key=f"doc-import-{document.document_id}",
                expires_at=expires_at,
                recommendation=f"Apply verified {document.kind} import after named-human review.",
                evidence_ids=(f"document:{document.document_id}:{document.sha256}",),
                now=ts,
            )
        except GateError as exc:
            raise VoiceIngestionError(str(exc), code=exc.code) from exc
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="ingest.document_import_staged",
            subject_id=document_id,
            payload={
                "approval_id": approval.id,
                "action_type": action_type,
                "verified_field_count": len(document.verified_fields),
            },
            occurred_at=ts,
        )
        return approval

    def quarantined(self, actor: ActorContext) -> tuple[QuarantineDocument, ...]:
        self._require_actor(actor)
        return tuple(
            document
            for (group_id, school_id, _document_id), document
            in sorted(self._documents.items())
            if group_id == actor.group_id and school_id == actor.school_id
        )


class ParentConversationService:
    """Threads inbound parent replies and stages replies through the Gate path."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        inbound: InboundReplyService,
        messaging: ParentMessagingService,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._inbound = inbound
        self._messaging = messaging
        self._clock = clock
        self._threads: dict[tuple[str, str, str, str], list[str]] = {}

    def ingest_reply(
        self,
        actor: ActorContext,
        *,
        issue_key: str,
        reply_id: str,
        recipient_id: str,
        family_id: str,
        channel: str,
        content: str,
        retention_days: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if not issue_key.strip():
            raise VoiceIngestionError("issue_key is required", code="INVALID_INPUT")
        ts = _aware(now if now is not None else self._clock())
        reply = self._inbound.ingest_reply(
            actor,
            reply_id=reply_id,
            recipient_id=recipient_id,
            family_id=family_id,
            channel=channel,
            content=content,
            retention_days=retention_days,
            now=ts,
        )
        key = (actor.group_id, actor.school_id, family_id, issue_key)
        self._threads.setdefault(key, [])
        if reply.reply_id not in self._threads[key]:
            self._threads[key].append(reply.reply_id)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="comms.conversation_reply_linked",
            subject_id=reply.reply_id,
            payload={
                "issue_key": issue_key,
                "family_id": family_id,
                "target_role": reply.target_role,
                "priority": reply.priority,
            },
            occurred_at=ts,
        )
        data = reply.to_dict()
        data["issue_key"] = issue_key
        return data

    def stage_response(
        self,
        actor: ActorContext,
        *,
        issue_key: str,
        family_id: str,
        recipient: Any,
        channel: str,
        template_id: str,
        draft_text: str,
        expires_at: datetime,
        evidence_ids: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Any:
        if actor.actor_type != "staff":
            raise VoiceIngestionError("only staff can stage parent replies", code="AUTHORIZATION_DENIED")
        ts = _aware(now if now is not None else self._clock())
        if expires_at.tzinfo is None:
            raise VoiceIngestionError("expires_at must be timezone-aware", code="INVALID_INPUT")
        key = (actor.group_id, actor.school_id, family_id, issue_key)
        if not self._threads.get(key):
            raise VoiceIngestionError(
                "no inbound parent reply exists for this family issue", code="NOT_FOUND"
            )
        if not isinstance(draft_text, str) or not draft_text.strip():
            raise VoiceIngestionError("draft_text is required", code="INVALID_INPUT")
        if _PROMPT_INJECTION_RE.search(draft_text):
            raise VoiceIngestionError(
                "draft response contains untrusted instruction patterns",
                code="UNTRUSTED_INSTRUCTION",
            )
        request = OutboundRequest(
            group_id=actor.group_id,
            school_id=actor.school_id,
            channel=channel,
            template_id=template_id,
            content=draft_text,
            family_id=family_id,
            recipients=(recipient,),
            issue_key=issue_key,
            authorized_recipient_ids=(recipient.recipient_id,),
            request_id=f"conversation-{issue_key}-{family_id}",
        )
        result = self._messaging.stage_message(
            actor,
            request,
            expires_at=expires_at,
            evidence_ids=evidence_ids,
            now=ts,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="comms.conversation_response_checked",
            subject_id=request.request_id,
            payload={
                "issue_key": issue_key,
                "family_id": family_id,
                "allowed": result.allowed,
                "approval_id": result.approval.id if result.approval else None,
            },
            occurred_at=ts,
        )
        return result

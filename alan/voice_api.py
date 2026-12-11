"""ALAN-1 Day 19 — push-to-talk voice: status, session, transcript turn, end.

Mounted at ``/api/v1/plugin/voice``.  Identity comes from the session; a voice
session belongs to the authenticated staff member inside the tenant, never to
the school mailbox.

What this build proves: a push-to-talk round-trip with a fixture STT, the
transcript stored on ``voice_sessions`` (no audio column, no audio bytes kept),
a redacted spoken form for TTS, and an explicit first-use consent.  What it
does not do: hold a WebRTC room, stream to LiveKit/Pipecat, run
faster-whisper/Piper, or approve anything.  The status endpoint names the exact
missing input for the self-hosted stack.

There is no approval, outbox, send or recording route.  Voice can produce text
for the chat spine; it cannot approve or execute.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import audit_log

from db_config import pg_connect
from tenant_context import school_scoped

from . import constants
from . import voice as voice_service


class VoiceConsent(BaseModel):
    transcription: bool = False
    call_assist: bool = False
    recording: bool = False


class VoiceStartRequest(BaseModel):
    mode: str = Field("push_to_talk", max_length=16)
    thread_id: Optional[str] = Field(None, max_length=24)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )
    consent: VoiceConsent = Field(default_factory=VoiceConsent)


class VoiceTurnRequest(BaseModel):
    # A small clip, never stored. 256 KB binary is ~350 KB base64.
    audio_b64: Optional[str] = Field(None, max_length=400_000)
    transcript: Optional[str] = Field(
        None, max_length=constants.VOICE_MAX_TRANSCRIPT_CHARS)
    # Hands-free only: the wake word must have fired. The fixture UI sets it
    # explicitly; a live VAD/wake-word engine would set it from the audio.
    wake_word: bool = False
    # Day 21: the UI locale. ``ar`` selects the Arabic fixture transcript and
    # marks the turn RTL; it is stored on the turn JSON, not in a new column.
    locale: str = Field("en", max_length=8)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


def _identity(request: Request) -> tuple[str, str, frozenset[str]]:
    school_id = str(getattr(request.state, "school_id", "") or "")
    person_id = str(getattr(request.state, "person_id", "") or "")
    permissions = frozenset(getattr(request.state, "permissions", []) or [])
    if not school_id or not person_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return school_id, person_id, permissions


def _require_chat(request: Request, action: str) -> tuple[str, str]:
    school_id, person_id, permissions = _identity(request)
    if constants.PERMISSION_CHAT in permissions:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required": constants.PERMISSION_CHAT},
    )
    raise HTTPException(
        status_code=403,
        detail=f"Permission '{constants.PERMISSION_CHAT}' is required",
    )


def _db():
    # Query connection (Phase C3): runtime role + tenant GUC from
    # tenant_context. Route handlers carry no school_id param (identity is
    # session-derived), so they rely on the ambient middleware scope; the
    # session helpers below are @school_scoped on their explicit school_id.
    # The body-supplied school_id field is never used for the GUC.
    return pg_connect(connect_timeout=3)


def _refuse(request: Request, status: int, code: str, detail: str, *,
            school_id: str, person_id: str) -> HTTPException:
    route = request.scope.get("route")
    action = f"{request.method} {getattr(route, 'path', request.url.path)}"
    audit_log.record(
        audit_log.EVENT_VOICE,
        action=action,
        outcome="voice_refused",
        actor=person_id,
        school_id=school_id,
        detail={"code": code},
    )
    return HTTPException(
        status_code=status,
        detail={"status": "REFUSED", "code": code, "detail": detail},
    )


@school_scoped
def _session_row(voice_id: str, school_id: str) -> Optional[dict[str, Any]]:
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT voice_id, school_id, person_id, thread_id, mode, "
                "provider, status, transcript, consent "
                "FROM voice_sessions WHERE voice_id = %s AND school_id = %s",
                (voice_id, school_id),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "voice_id": row[0],
        "school_id": row[1],
        "person_id": row[2],
        "thread_id": row[3],
        "mode": row[4],
        "provider": row[5],
        "status": row[6],
        "transcript": row[7] or [],
        "consent": row[8] or {},
    }


@school_scoped
def _thread_owned(thread_id: str, school_id: str, person_id: str) -> bool:
    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM chat_threads WHERE thread_id = %s "
                "AND school_id = %s AND created_by = %s",
                (thread_id, school_id, person_id),
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin/voice", tags=["alan-voice"])

    @router.get("/status")
    def voice_status(request: Request) -> dict[str, Any]:
        """What works now and the exact input the live stack needs."""
        _require_chat(request, "GET /api/v1/plugin/voice/status")
        return {"status": "OK", **voice_service.voice_stack_status()}

    @router.post("/sessions", status_code=201)
    def start_session(body: VoiceStartRequest, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/voice/sessions")
        mode = str(body.mode or "").strip()
        if mode not in constants.VOICE_ACTIVE_MODES:
            raise _refuse(request, 400, "VOICE_MODE_UNAVAILABLE",
                          "This voice mode is not available in this build.",
                          school_id=school_id, person_id=person_id)
        try:
            consent = voice_service.consent_record(
                body.consent.model_dump(), mode)
        except voice_service.VoiceError as exc:
            raise _refuse(request, 403, exc.code, str(exc),
                          school_id=school_id, person_id=person_id) from exc
        if body.thread_id and not _thread_owned(
                body.thread_id, school_id, person_id):
            raise _refuse(request, 404, "THREAD_NOT_FOUND",
                          "The conversation does not belong to this user.",
                          school_id=school_id, person_id=person_id)
        voice_id = f"vo_{uuid.uuid4().hex[:16]}"
        stack = voice_service.voice_stack_status()
        provider = str(stack["stt"]["provider"])
        conn = _db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO voice_sessions "
                    "(voice_id, school_id, person_id, thread_id, mode, provider, "
                    " status, consent) VALUES (%s, %s, %s, %s, %s, %s, "
                    " 'ACTIVE', %s::jsonb)",
                    (voice_id, school_id, person_id, body.thread_id, mode,
                     provider, json.dumps(consent)),
                )
            conn.commit()
        finally:
            conn.close()
        audit_log.record(
            audit_log.EVENT_VOICE,
            action="POST /api/v1/plugin/voice/sessions",
            outcome="voice_session_started",
            actor=person_id,
            school_id=school_id,
            detail={"mode": mode, "provider": provider,
                    "consent_version": consent["version"]},
        )
        return {
            "status": "OK",
            "voice_id": voice_id,
            "mode": mode,
            "provider": provider,
            "state": "ACTIVE",
            "consent": consent,
            "speaks_by_default": mode != "call_assist",
            "can_approve": False,
            "audio_retained": False,
            "text_fallback": True,
        }

    @router.post("/sessions/{voice_id}/turns")
    def voice_turn(voice_id: str, body: VoiceTurnRequest,
                   request: Request) -> dict[str, Any]:
        """One push-to-talk release: audio → transcript (fixture) → text.

        The audio is inspected only for size; it is never stored or logged. A
        supplied ``transcript`` is the text fallback. The returned text is
        PII-scrubbed before it is stored, spoken or sent to chat.
        """
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/voice/turns")
        row = _session_row(voice_id, school_id)
        if row is None:
            raise _refuse(request, 404, "VOICE_SESSION_NOT_FOUND",
                          "No such voice session for this school.",
                          school_id=school_id, person_id=person_id)
        if row["person_id"] != person_id:
            raise _refuse(request, 403, "VOICE_SESSION_NOT_YOURS",
                          "This voice session belongs to another staff member.",
                          school_id=school_id, person_id=person_id)
        if row["status"] != "ACTIVE":
            raise _refuse(request, 409, "VOICE_SESSION_ENDED",
                          "This voice session has ended.",
                          school_id=school_id, person_id=person_id)
        mode = str(row["mode"] or "push_to_talk")
        if mode == "hands_free" and not body.wake_word:
            raise _refuse(request, 400, "WAKE_WORD_REQUIRED",
                          "Hands-free needs an explicit wake word.",
                          school_id=school_id, person_id=person_id)
        turns = row["transcript"] if isinstance(row["transcript"], list) else []
        if len(turns) >= constants.VOICE_MAX_TURNS:
            raise _refuse(request, 429, "VOICE_TURN_LIMIT",
                          "This session reached its turn limit.",
                          school_id=school_id, person_id=person_id)

        audio = b""
        if body.audio_b64:
            try:
                audio = base64.b64decode(body.audio_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise _refuse(request, 422, "AUDIO_INVALID",
                              "The audio payload is not valid base64.",
                              school_id=school_id, person_id=person_id) from exc
            if len(audio) > constants.VOICE_MAX_AUDIO_BYTES:
                raise _refuse(request, 413, "AUDIO_TOO_LARGE",
                              "The audio clip exceeds the 256 KB cap.",
                              school_id=school_id, person_id=person_id)
        supplied = (body.transcript or "").strip()
        if not audio and not supplied:
            raise _refuse(request, 422, "VOICE_TRANSCRIPT_REQUIRED",
                          "Send an audio clip or a transcript.",
                          school_id=school_id, person_id=person_id)

        backend = voice_service.FixtureSTTBackend()
        locale = voice_service.normalize_locale(body.locale)
        try:
            raw = backend.transcribe(
                audio,
                prompt=supplied or voice_service.fixture_transcript(
                    mode, locale),
            )
        except voice_service.VoiceError as exc:
            raise _refuse(request, 422, exc.code, str(exc),
                          school_id=school_id, person_id=person_id) from exc
        text, redactions = voice_service.scrub_transcript(raw)
        if not text:
            raise _refuse(request, 422, "VOICE_TRANSCRIPT_EMPTY",
                          "The transcript was empty after redaction.",
                          school_id=school_id, person_id=person_id)
        turn = {
            "role": "user",
            "text": text[:constants.VOICE_MAX_TRANSCRIPT_CHARS],
            "provider": backend.id,
            "locale": locale,
            "rtl": locale == "ar",
            "redactions": redactions,
            "audio_stored": False,
            "at": voice_service._now(),
        }
        conn = _db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE voice_sessions SET transcript = transcript || %s::jsonb "
                    "WHERE voice_id = %s AND school_id = %s AND person_id = %s",
                    (json.dumps([turn]), voice_id, school_id, person_id),
                )
            conn.commit()
        finally:
            conn.close()
        audit_log.record(
            audit_log.EVENT_VOICE,
            action="POST /api/v1/plugin/voice/turns",
            outcome="voice_turn",
            actor=person_id,
            school_id=school_id,
            detail={"provider": backend.id, "mode": mode,
                    "locale": locale, "wake_word": body.wake_word,
                    "chars": len(text), "redactions": redactions,
                    "audio_bytes": len(audio), "audio_stored": False},
        )
        return {
            "status": "OK",
            "voice_id": voice_id,
            "transcript": text,
            "provider": backend.id,
            "mode": mode,
            "locale": locale,
            "rtl": locale == "ar",
            "redactions": redactions,
            "audio_stored": False,
            # Call assist shows a suggestion and never speaks by default.
            "speak": mode != "call_assist",
            "suggestion": mode == "call_assist",
            # The UI speaks the assistant answer, never this user text.
            "can_approve": False,
            "text_fallback": True,
        }

    @router.post("/sessions/{voice_id}/end")
    def end_session(voice_id: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/voice/end")
        row = _session_row(voice_id, school_id)
        if row is None:
            raise _refuse(request, 404, "VOICE_SESSION_NOT_FOUND",
                          "No such voice session for this school.",
                          school_id=school_id, person_id=person_id)
        if row["person_id"] != person_id:
            raise _refuse(request, 403, "VOICE_SESSION_NOT_YOURS",
                          "This voice session belongs to another staff member.",
                          school_id=school_id, person_id=person_id)
        conn = _db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE voice_sessions SET status = 'ENDED', ended_at = NOW() "
                    "WHERE voice_id = %s AND school_id = %s AND person_id = %s "
                    "AND status = 'ACTIVE'",
                    (voice_id, school_id, person_id),
                )
            conn.commit()
        finally:
            conn.close()
        audit_log.record(
            audit_log.EVENT_VOICE,
            action="POST /api/v1/plugin/voice/end",
            outcome="voice_session_ended",
            actor=person_id,
            school_id=school_id,
            detail={"turns": len(row["transcript"] or [])},
        )
        return {
            "status": "OK",
            "voice_id": voice_id,
            "state": "ENDED",
            "turns": len(row["transcript"] or []),
            "can_approve": False,
        }

    @router.get("/sessions/{voice_id}")
    def read_session(voice_id: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/voice/session")
        row = _session_row(voice_id, school_id)
        if row is None or row["person_id"] != person_id:
            raise _refuse(request, 404, "VOICE_SESSION_NOT_FOUND",
                          "No such voice session for this user.",
                          school_id=school_id, person_id=person_id)
        return {
            "status": "OK",
            "voice_id": row["voice_id"],
            "mode": row["mode"],
            "provider": row["provider"],
            "state": row["status"],
            "thread_id": row["thread_id"],
            "speaks_by_default": row["mode"] != "call_assist",
            "turns": row["transcript"],
            "consent": row["consent"],
            "audio_retained": False,
            "can_approve": False,
        }

    return router

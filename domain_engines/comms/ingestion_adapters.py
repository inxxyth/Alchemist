"""P5.25 provider ports/adapters for TTS, transcripts and OCR extraction.

Offline/deterministic paths remain first-class: missing credentials fail closed
or fall back to deterministic scripts/extraction, never inventing content.
Injection quarantine, PII scrubbing, uploader != verifier and Gate-staged
imports stay in the existing domain services.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping, Optional, Sequence

from domain_engines.comms.voice_ingestion import (
    BriefingItem,
    MeetingTranscriptService,
    TranscriptSegment,
    VoiceBriefingService,
)

TTS_BASE_ENV = "MSOE_TTS_API_BASE_URL"
TTS_TOKEN_ENV = "MSOE_TTS_ACCESS_TOKEN"
TRANSCRIPT_BASE_ENV = "MSOE_TRANSCRIPT_API_BASE_URL"
TRANSCRIPT_TOKEN_ENV = "MSOE_TRANSCRIPT_ACCESS_TOKEN"
OCR_BASE_ENV = "MSOE_OCR_API_BASE_URL"
OCR_TOKEN_ENV = "MSOE_OCR_ACCESS_TOKEN"
_FIELD_LINE_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_ -]{0,40}):\s*(.+?)\s*$")


class IngestionProviderError(RuntimeError):
    def __init__(self, message: str, *, code: str = "INGESTION_PROVIDER_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _env(env: Mapping[str, str], name: str) -> str:
    value = str(env.get(name, "")).strip()
    if not value:
        raise IngestionProviderError(
            f"Required provider setting {name} is not configured.",
            code="PROVIDER_NOT_CONFIGURED",
        )
    return value


class ProviderTtsAdapter:
    """Provider TTS port adapter; injectable transport for fake-provider tests."""

    def __init__(
        self,
        *,
        env: Mapping[str, str],
        transport: Any,
        timeout: float = 10.0,
    ) -> None:
        if timeout <= 0:
            raise IngestionProviderError("timeout must be positive", code="CONFIG_ERROR")
        self._env = env
        self._transport = transport
        self._timeout = float(timeout)

    def __repr__(self) -> str:
        return "ProviderTtsAdapter()"

    def synthesize(self, *, text: str, locale: str = "en", timeout: float = 10.0) -> Mapping[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise IngestionProviderError("briefing text is required", code="INVALID_INPUT")
        base = _env(self._env, TTS_BASE_ENV).rstrip("/")
        token = _env(self._env, TTS_TOKEN_ENV)
        if not base.startswith("https://") and not base.startswith("http://127.0.0.1"):
            raise IngestionProviderError("TTS base URL must use https.", code="CONFIG_ERROR")
        payload = json.dumps(
            {"text": text, "locale": locale or "en", "format": "mp3"},
            sort_keys=True,
        ).encode("utf-8")
        try:
            status, _headers, raw = self._transport.request(
                "POST",
                f"{base}/v1/synthesize",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                body=payload,
                timeout=min(self._timeout, float(timeout or self._timeout)),
            )
        except IngestionProviderError:
            raise
        except Exception as exc:
            raise IngestionProviderError(
                "TTS provider request failed.", code="PROVIDER_UNAVAILABLE"
            ) from exc
        if status >= 400:
            raise IngestionProviderError(
                f"TTS provider rejected the request with status {status}.",
                code="PROVIDER_REJECTED",
            )
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IngestionProviderError(
                "TTS provider returned invalid JSON.", code="INVALID_PROVIDER_RESPONSE"
            ) from exc
        audio_ref = str(data.get("audio_ref") or data.get("id") or "").strip() if isinstance(data, Mapping) else ""
        if not audio_ref:
            raise IngestionProviderError(
                "TTS provider response missing audio reference.",
                code="INVALID_PROVIDER_RESPONSE",
            )
        return {"audio_ref": audio_ref, "locale": locale or "en", "offline": False}


def build_voice_briefing(
    actor,
    service: VoiceBriefingService,
    *,
    briefing_id: str,
    items: Sequence[BriefingItem],
    locale: Optional[str] = None,
    tts_adapter: Optional[ProviderTtsAdapter] = None,
    now=None,
):
    """Build a briefing; offline env keeps deterministic text with zero TTS calls."""
    return service.build_briefing(
        actor,
        briefing_id=briefing_id,
        items=items,
        locale=locale,
        transport=tts_adapter,
        now=now,
    )


class ProviderTranscriptAdapter:
    """Fetch meeting transcript segments from a provider port and ingest safely."""

    def __init__(
        self,
        *,
        env: Mapping[str, str],
        transport: Any,
        service: MeetingTranscriptService,
        timeout: float = 10.0,
    ) -> None:
        if timeout <= 0:
            raise IngestionProviderError("timeout must be positive", code="CONFIG_ERROR")
        self._env = env
        self._transport = transport
        self._service = service
        self._timeout = float(timeout)

    def import_meeting(
        self,
        actor,
        *,
        transcript_id: str,
        meeting_id: str,
        provider_meeting_id: str,
        now=None,
    ):
        base = _env(self._env, TRANSCRIPT_BASE_ENV).rstrip("/")
        token = _env(self._env, TRANSCRIPT_TOKEN_ENV)
        if not base.startswith("https://") and not base.startswith("http://127.0.0.1"):
            raise IngestionProviderError("Transcript base URL must use https.", code="CONFIG_ERROR")
        try:
            status, _headers, raw = self._transport.request(
                "GET",
                f"{base}/v1/meetings/{provider_meeting_id}/transcript",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                body=None,
                timeout=self._timeout,
            )
        except IngestionProviderError:
            raise
        except Exception as exc:
            raise IngestionProviderError(
                "Transcript provider request failed.", code="PROVIDER_UNAVAILABLE"
            ) from exc
        if status >= 400:
            raise IngestionProviderError(
                f"Transcript provider rejected the request with status {status}.",
                code="PROVIDER_REJECTED",
            )
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IngestionProviderError(
                "Transcript provider returned invalid JSON.", code="INVALID_PROVIDER_RESPONSE"
            ) from exc
        raw_segments = data.get("segments") if isinstance(data, Mapping) else None
        if not isinstance(raw_segments, list) or not raw_segments:
            raise IngestionProviderError(
                "Transcript provider response missing segments.", code="INVALID_PROVIDER_RESPONSE"
            )
        segments: list[TranscriptSegment] = []
        for row in raw_segments:
            if not isinstance(row, Mapping):
                raise IngestionProviderError("Transcript segment is invalid.", code="INVALID_PROVIDER_RESPONSE")
            segments.append(
                TranscriptSegment(
                    segment_id=str(row.get("segment_id") or ""),
                    speaker=str(row.get("speaker") or "unknown"),
                    text=str(row.get("text") or ""),
                    at=str(row.get("at") or ""),
                )
            )
        return self._service.ingest(
            actor,
            transcript_id=transcript_id,
            meeting_id=meeting_id,
            segments=segments,
            now=now,
        )


class OcrExtractionAdapter:
    """OCR provider port with deterministic offline field-line fallback."""

    def __init__(
        self,
        *,
        provider: Optional[Callable[[bytes, str, str], Mapping[str, Any] | Sequence[Mapping[str, Any]]]] = None,
    ) -> None:
        self._provider = provider

    def extract(self, *, content: bytes, media_type: str, kind: str) -> list[dict[str, Any]]:
        if self._provider is not None:
            try:
                result = self._provider(bytes(content), media_type, kind)
            except Exception as exc:
                raise IngestionProviderError(
                    "OCR provider failed to extract this document.",
                    code="PROVIDER_UNAVAILABLE",
                ) from exc
            rows: list[dict[str, Any]] = []
            if isinstance(result, Mapping):
                for field, value in sorted(result.items()):
                    rows.append({"field": str(field), "value": str(value), "confidence": 0.9})
            elif isinstance(result, (list, tuple)):
                for item in result:
                    if isinstance(item, Mapping) and "field" in item and "value" in item:
                        rows.append(dict(item))
            if rows:
                return rows
        # Deterministic fallback mirrors the offline field-line extractor.
        text = bytes(content).decode("utf-8", errors="ignore")
        fallback: list[dict[str, Any]] = []
        for line in text.splitlines():
            match = _FIELD_LINE_RE.match(line)
            if match:
                fallback.append(
                    {
                        "field": match.group(1).strip(),
                        "value": match.group(2).strip(),
                        "confidence": 0.5,
                    }
                )
        return fallback

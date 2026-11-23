# Voice — push-to-talk, consent and the offline fallback

ALAN-1 Day 19. This is the operator guide for the Alan voice surface. It covers
what ships, what the API guarantees, and the exact input the self-hosted voice
stack still needs.

## 1. What ships

- **Push-to-talk** in the Alan composer: hold the mic (or hold Space/Enter when
  it is focused) and speak; release to send.
- The transcript is an ordinary chat message. The assistant answers through the
  existing chat spine, and the answer is read aloud locally.
- **Mute** is one tap. **Barge-in**: pressing while the answer is speaking
  stops the speech; pressing while it is thinking cancels the run and listens
  again.
- **“Read this answer”** on any assistant message.
- **Text fallback is always available.** The composer is never disabled by a
  voice failure; a missing stack, an empty transcript or a refused turn leaves
  typing untouched.
- **First-use consent** explains transcription and retention. Declining leaves
  the mic idle and the composer usable.
- **No approval path.** Voice can produce text; it cannot approve, execute or
  send. There is no voice approval route in the API or the UI.

## 2. Flow

```text
browser (Alan composer)
  ├─ press            → POST /api/v1/plugin/voice/sessions   (consent, person, thread)
  ├─ release          → POST /api/v1/plugin/voice/sessions/{id}/turns
  │                        fixture STT (or a supplied transcript)
  │                        → PII-scrubbed text
  ├─ chat             → POST /api/v1/chat/threads/{id}/messages (existing spine)
  ├─ answer           → SSE run/message events
  └─ speak            → local speechSynthesis (1–3 sentences, PII-safe)
```

The transcript is stored on `voice_sessions.transcript` **and** in the chat
thread. The voice row is scoped by `school_id` + `person_id`; the thread must
belong to the same person.

## 3. API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/plugin/voice/status` | fixture/live state and the exact missing input |
| `POST` | `/api/v1/plugin/voice/sessions` | start a push-to-talk session (consent required) |
| `POST` | `/api/v1/plugin/voice/sessions/{id}/turns` | one release: audio or text → transcript |
| `POST` | `/api/v1/plugin/voice/sessions/{id}/end` | close the session |
| `GET` | `/api/v1/plugin/voice/sessions/{id}` | the caller's own session and turns |

Typed refusals (audited, no approval/outbox row):

| Code | Meaning |
|---|---|
| `VOICE_CONSENT_REQUIRED` | transcription consent was not explicit |
| `RECORDING_NOT_SUPPORTED` | recording is not part of this build |
| `VOICE_MODE_UNAVAILABLE` | only `push_to_talk` is available today |
| `THREAD_NOT_FOUND` | the conversation does not belong to the caller |
| `VOICE_SESSION_NOT_FOUND` | no such session in this tenant |
| `VOICE_SESSION_NOT_YOURS` | the session belongs to another staff member |
| `VOICE_SESSION_ENDED` | the session is closed |
| `VOICE_TURN_LIMIT` | 20 turns per session |
| `AUDIO_INVALID` / `AUDIO_TOO_LARGE` | bad base64, or more than 256 KB |
| `VOICE_TRANSCRIPT_REQUIRED` / `VOICE_TRANSCRIPT_EMPTY` | nothing to send |

## 4. Privacy and retention

- **No audio is stored.** The request body is decoded only to check the size,
  then discarded. The `voice_sessions` table has **no audio column**; only the
  transcript and the consent record are persisted.
- The transcript is scrubbed for e-mail, Emirates ID, mobile and landline
  numbers **before** it is stored, returned or spoken. Numbers that are not
  hard identifiers (a grade, a count) are preserved exactly.
- TTS reads the assistant answer, not the raw user text, and trims it to three
  sentences / 400 characters.
- Consent is stored with a version (`2026-11-23`), `explicit: true`,
  `recording: false`, `audio_retained: false`.
- The audit row for a turn carries provider, character count, redaction count
  and audio byte count — never the transcript or the audio.
- Per-person and per-tenant isolation is enforced on every read and turn.

## 5. Live stack: BLOCKED

The sovereign stack (LiveKit + Pipecat + faster-whisper + Piper + Silero VAD)
is **not configured** in this environment. The status endpoint reports:

- `stt.status = "FIXTURE"`, missing input
  `MSOE_VOICE_LIVEKIT_URL` and `MSOE_VOICE_STT_MODEL`;
- `tts.status = "BROWSER_FALLBACK"`, missing input `MSOE_VOICE_TTS_VOICE`;
- `live_stack.status = "BLOCKED"`.

With the LiveKit endpoint and the model configured, the STT half flips to
`READY`; the browser TTS remains the fallback until a Piper voice is configured.
No cloud voice key is read, and `MSOE_LLM_EXTERNAL=off` keeps the whole path
offline.

What is **proven** today: one full round-trip through the real endpoint and the
real chat spine with the fixture STT (`“How many students are in Grade 8?”` →
`“Grade 8 has 12 active student(s).”`), spoken through a local
`speechSynthesis`. What is **not** proven: streaming ASR/TTS over WebRTC,
barge-in against a real audio stream, and Arabic acoustic quality. Those need
the missing inputs above.

## 6. Proof commands

```bash
python3 -m pytest -q test_alan_voice.py test_alan_voice_api.py   # 26
npm --prefix web test                                            # 246
cd web && npx playwright test e2e/voice.spec.ts                  # 1
make test
```

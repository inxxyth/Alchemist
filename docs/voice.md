# Voice — push-to-talk, hands-free, call assist and the offline fallback

ALAN-1 Days 19–21. This is the operator guide for the Alan voice surface. It
covers what ships, what the API guarantees, and the exact input the self-hosted
voice stack still needs.

## 1. What ships

- **Push-to-talk** in the Alan composer: hold the mic (or hold Space/Enter when
  it is focused) and speak; release to send.
- The transcript is an ordinary chat message. The assistant answers through the
  existing chat spine, and the answer is read aloud locally.
- **Mute** is one tap in every mode. It stops speech and listening, cancels an
  in-flight turn, marks the hands-free/call-assist indicator `Muted`, and never
  disables the text composer. Unmute returns to `Idle`; it never auto-resumes a
  listening mode.
- **Barge-in** works in all three modes. Pressing the mic or pressing Escape
  while an answer is speaking stops TTS and cancels the run (push-to-talk lands
  on `Listening`; hands-free/call assist land on `Idle`). One visible,
  keyboard-reachable **Stop voice** control is always in the voice status area
  while the surface is active. A cancelled turn never posts its transcript.
- **“Read this answer”** on any assistant message; Escape or mute stops it too.
- **Arabic** uses the existing offline router. The fixture transcript
  `“كم عدد الطلاب في الصف ٩؟”` reaches the chat as RTL text, the answer keeps
  its citation/metric or typed Arabic refusal, and the local read-aloud uses
  `lang="ar-AE"`. The English fixture is unchanged.
- **Offline** (`MSOE_LLM_EXTERNAL=off`) runs the whole flow. When
  `speechSynthesis` is missing, throws, or has no installed voice, the
  transcript and answer stay readable, a localized note explains the missing
  playback, and the state returns to `Idle`.
- **Text fallback is always available.** The composer is never disabled by a
  voice failure; a missing stack, an empty transcript or a refused turn leaves
  typing untouched.
- **First-use consent** explains transcription and retention. Declining leaves
  the mic idle and the composer usable.
- **Hands-free** (Day 20): explicitly started from the mode selector; a
  visible indicator; each turn needs a wake word (`“Hey Alan”`); mute/end at
  any time. Nothing listens before Start.
- **Call assist** (Day 20): explicitly started with its own consent;
  transcribes only the staff member's side of the call; shows the grounded
  answer, policy citations and next steps in chat; **never speaks by default**
  and never records. The explicit “Read this answer” button is the only TTS.
- **No approval path.** Voice can produce text; it cannot approve, execute or
  send. There is no voice approval route in the API or the UI.

## 2. Flow

```text
browser (Alan composer)
  ├─ press            → POST /api/v1/plugin/voice/sessions   (consent, person, thread)
  ├─ release          → POST /api/v1/plugin/voice/sessions/{id}/turns
  │                        locale + fixture STT (or a supplied transcript)
  │                        → PII-scrubbed text
  ├─ chat             → POST /api/v1/chat/threads/{id}/messages (existing spine)
  ├─ answer           → SSE run/message events
  └─ speak            → local speechSynthesis (1–3 sentences, PII-safe,
                         `en-GB` or `ar-AE`)
```

The transcript is stored on `voice_sessions.transcript` **and** in the chat
thread. The voice row is scoped by `school_id` + `person_id`; the thread must
belong to the same person.

## 3. API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/plugin/voice/status` | fixture/live state and the exact missing input |
| `POST` | `/api/v1/plugin/voice/sessions` | start a `push_to_talk`, `hands_free` or `call_assist` session (consent required) |
| `POST` | `/api/v1/plugin/voice/sessions/{id}/turns` | one turn: audio or text → transcript; `locale` (`en`/`ar`) selects the fixture; `wake_word` is required for hands-free |
| `POST` | `/api/v1/plugin/voice/sessions/{id}/end` | close the session |
| `GET` | `/api/v1/plugin/voice/sessions/{id}` | the caller's own session and turns |

Typed refusals (audited, no approval/outbox row):

| Code | Meaning |
|---|---|
| `VOICE_CONSENT_REQUIRED` | transcription consent was not explicit |
| `RECORDING_NOT_SUPPORTED` | recording is not part of this build |
| `VOICE_MODE_UNAVAILABLE` | `phone`/unknown mode; the three staff modes are available |
| `WAKE_WORD_REQUIRED` | a hands-free turn without the wake word |
| `CALL_ASSIST_CONSENT_REQUIRED` | call assist started without its own acknowledgement |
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
- The transcript is scrubbed for e-mail, Emirates ID, mobile and a spaced UAE
  landline (e.g. `04 123 4567`) **before** it is stored, returned or spoken.
  Arabic text is scrubbed by the same deterministic patterns; ordinary school
  numbers (a grade, a count, a year) are preserved exactly.
- The turn stores `locale`/`rtl` on the transcript JSON; there is **no new
  column and no DDL** for Day 21.
- TTS reads the assistant answer, not the raw user text, and trims it to three
  sentences / 400 characters. Arabic `؟`/`.` sentence boundaries are honoured.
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
- `modes.hands_free.status = "FIXTURE"`, missing input the same two plus
  `MSOE_VOICE_WAKE_MODEL`;
- `modes.call_assist.status = "FIXTURE"`, `speaks_by_default: false`;
- `live_stack.status = "BLOCKED"`.

With the LiveKit endpoint and the model configured, the STT half flips to
`READY`; the browser TTS remains the fallback until a Piper voice is configured.
No cloud voice key is read, and `MSOE_LLM_EXTERNAL=off` keeps the whole path
offline.

What is **proven** today:

- push-to-talk: `“How many students are in Grade 8?”` → `“Grade 8 has 12
  active student(s).”`, spoken locally;
- hands-free: explicit start, wake-word-gated turn, `“How many students are in
  Grade 9?”` → `“Grade 9 has 19 active student(s).”`, spoken locally;
- call assist: explicit consent, the policy question `“What does the attendance
  policy say about a third absence?”` → a clause-backed answer with a policy
  pill, **not spoken automatically**, plus an explicit read-aloud;
- Arabic push-to-talk: `“كم عدد الطلاب في الصف ٩؟”` → the grounded Grade 9
  answer with its evidence, RTL transcript and `ar-AE` read-aloud;
- barge-in/mute/Stop in all three modes, including cancelling a turn that was
  still `Thinking` and stopping an explicit “Read this answer” utterance;
- missing `speechSynthesis`: readable transcript/answer, localized note, `Idle`.

What is **not** proven: streaming ASR/TTS over WebRTC, a real wake-word/VAD
engine, barge-in against a real audio stream, and Arabic acoustic quality.
Those need the missing inputs above.

## 6. Proof commands

```bash
python3 -m pytest -q test_alan_voice.py test_alan_voice_api.py \
  test_alan_arabic.py                                           # 65
make test                                                       # 619 pytest, 14/14 live
python3 -m pytest --collect-only -q                             # 803
npm --prefix web test                                           # 253
npm --prefix web run build                                      # 162.91 kB gzip
cd web && npx playwright test e2e/voice.spec.ts                 # 9
cd web && npx playwright test e2e/plugin.spec.ts e2e/chat.spec.ts \
  e2e/approvals.spec.ts e2e/artifact-viewer.spec.ts e2e/templates.spec.ts \
  e2e/rtl-arabic.spec.ts e2e/connectors.spec.ts e2e/whatsapp.spec.ts \
  e2e/teams.spec.ts e2e/host.spec.ts e2e/voice.spec.ts          # 43
```

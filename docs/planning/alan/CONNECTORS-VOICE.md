# ALAN — Sovereign Agent, Connectors, Voice (Final Addendum)

**Status:** final planning addendum. Amends `docs/planning/alan/PLAN.md`.
**Saved:** 2026-11-12.
**Owner:** founder.
**Product:** Alan — the sovereign agent of Alchemist.
**Company:** Alchemist.

---

## 0. Correction, in one paragraph

Alan is **not** a thin client that forwards text to a backend and prettifies the
reply. Alan is the **server-side sovereign agent runtime** and the plugin
persona. The plugin is the face; Alan Core owns the conversation state, routing,
subagent orchestration, memory, tool calls, evidence, work summaries and
approval proposals. The Alchemist domain services and the school database remain
the authoritative source for school facts, policy checks, evidence and writes;
Alan never becomes that authority. Connectors such as Gmail, WhatsApp, Microsoft
365, Calendar and Drive are **tenant-scoped, permissioned,
read/draft-by-default** capabilities. Every outbound action is staged for human
approval. Voice is a first-class channel, not a TTS afterthought.

“Source of truth” here is a **data-governance term**, not a statement that
Alchemist is only a database. Alchemist is the domain engine behind Alan:
roster, attendance, fees, clinic, grading, SEN, curriculum, policy, approvals,
ROI, evidence and audit. Those services are the capability. Alan is the
conversation and orchestration layer that invokes them.

The clean sentence:

> Alan is the sovereign school agent. The plugin is how you meet him. Alchemist
> is the data and policy engine behind him. The school still owns the data and
> the final decision.

---

## 1. What “sovereign” means here

| Claim | Meaning |
|---|---|
| **Sovereign runtime** | Alan Core runs inside the school's Alchemist instance/tenant. Conversation state, memory, tool calls, evidence and artifacts stay there. |
| **School-owned data** | The school database is the authoritative record for facts. Alan reads it; he does not fork it. |
| **Domain services are the product** | Compliance, curriculum, clinic, grading, SEN, portal, comms and ROI are not “just data”. They perform the policy checks, produce the evidence, enforce the approvals and write the audit trail. |
| **School-owned policy** | Every claim is grounded in the school's versioned policy pack / Ministry policy graph. No generic web knowledge. Every citation carries a clause id and pack version. |
| **School-owned connectors** | Gmail/WhatsApp/Microsoft tokens belong to the school, are encrypted per tenant, and can be revoked. |
| **Model optional** | `MSOE_LLM_EXTERNAL=off` keeps a deterministic path. No vendor lock. |
| **Human sovereign** | Alan can read, explain, render and propose. A named human approves every write. |
| **Auditable** | Every plan, tool call, evidence pack, file and approval is persisted and scoped to the school. |
| **No arbitrary execution** | No shell, no arbitrary code, no arbitrary browser control. Typed tools, allowlisted connectors, bounded subagents. |

This is the difference between “a chatbot wrapper” and “an agent you can put in
front of an inspector”.

### 1.1 What Alchemist is — and is not

| Layer | What it owns | What it is not |
|---|---|---|
| **Data plane** | Postgres, Neo4j, SIS/connector state — the authoritative school record | Not the whole product |
| **Domain service plane** | Compliance, curriculum, substitutes, clinic, grading, SEN, portal, comms, ROI — the policy checks, evidence, approvals, audit | Not “dumb CRUD”; this is where the school's rules actually run |
| **Alan Core** | Conversation, routing, subagents, memory, voice, synthesis, work summary | Not a source of school facts; not a replacement for the services |
| **Plugin** | The embedded Overview + chat + voice surface | Not a separate destination site |

If Alan answered from the model instead of the services, he would be a generic
chatbot and the school could not defend the answer. If the services had no Alan,
they would be powerful automations with no single calm operator. Alan is the
conductor; the services are the orchestra. The conductor does not replace the
violins.

A useful analogy: Alchemist is the school's **records office, compliance desk,
clinic, grading office, timetable office and approval ledger** in one engine.
Alan is the **chief of staff** who knows every desk, asks the right one for the
work, brings back the evidence and tells the principal what needs a signature.
The chief of staff is not “just a messenger”, and the desks are not “just a
database”.

---

## 2. Alan vs Hermes: capability parity, not plugin parity

Hermes Agent demonstrates the capability model:

- messaging gateways (Telegram, Discord, Slack, WhatsApp, Signal, Email);
- voice memo + live voice + TTS;
- cron/proactive automations;
- subagents and parallel workstreams;
- persistent memory and skills;
- browser control;
- scheduled reports.

Alan borrows the **capability model**, not the 764-plugin catalogue:

| Hermes capability | Alan equivalent | School rule |
|---|---|---|
| Messaging gateway | Gmail, WhatsApp Business, Microsoft 365, Slack/Teams (optional) | Read/draft; send requires approval |
| Voice | WebRTC voice mode, push-to-talk, call assist | No voice-only approvals; no covert recording |
| Cron | Alan proactive worker: morning brief, weekly ROI, event briefs | Read-only briefs; no auto-send |
| Subagents | In-process school subagents | Filtered tools, permission intersection, max 3 |
| Memory/skills | School preferences + artifact template specs | No student PII; user can delete |
| Browser control | Playwright/Stagehand + host bridge + Live View | Portal prepare; submit only after approval |
| Files | DOCX/XLSX/PPTX/PDF artifacts | Templates only; no macros |
| TUI/desktop | Plugin inside the school system | Not a separate app |

We will **not** import Hermes's plugin catalogue, shell sandbox, or autonomous
skill creation. Alan is narrower on purpose: school data, school policy, school
approval.

---

## 3. Connector layer

### 3.1 Connector catalog (v1)

| Connector | Inbound | Outbound | Default |
|---|---|---|---|
| **Gmail / Google Workspace** | read threads, labels, attachments; summarize; detect parent/staff mail | create **draft**; send only via approval | read + draft |
| **Microsoft 365 / Outlook** | read mail, calendar | draft mail; send via approval | read + draft |
| **Microsoft Teams** (via Composio) | read channels, chats and meeting metadata | stage a message; one human click approves and the outbox sends | read + draft |
| **Google Calendar / Outlook Calendar** | read events, availability, school calendar | create/update event only via approval | read |
| **Google Drive / OneDrive / SharePoint** | read files, attach to artifacts | upload artifact only via approval | read |
| **WhatsApp Business Cloud** | inbound webhook messages, media, delivery status | template message only via approval; no unofficial WhatsApp Web | read + draft |
| **SMS / Twilio** | inbound optional | send via approval | optional |
| **Slack / Telegram** | channel/DM read optional | draft/send via approval | optional |
| **SIS connectors** | roster, attendance, fees, staff, SEN | no write except existing approval path | existing |
| **Portals (ADEK/MoE/Phoenix)** | prepare/readback | submit only via approval | prepare |
| **Artifact storage** | list/download | render/store | native |

**WhatsApp rule:** official WhatsApp Business Cloud API only. No scraping, no
personal WhatsApp Web automation, no unofficial bridge. Template messages must
be approved by Meta; the school owns the business account.

**Gmail rule:** `gmail.readonly` + `gmail.compose` by default. `gmail.send` is
only used inside an approved outbox action, never directly from Alan.

**Microsoft rule:** `Mail.Read`, `Mail.Send` (approval), `Calendars.Read`,
`Files.Read`, Teams read scopes; least privilege. **Composio supplies the OAuth
app**, so Alchemist registers no Azure application — but the school's M365
**tenant admin still consents once** to the scopes. A consent cannot be
delegated to an individual teacher.

**Teams is not a bot by default.** Composio exposes action tools (read/send
messages, read meetings). Real-time meeting participation needs a media bot
(Bot Framework + Graph Communications) or a hosted meeting-bot provider; that
is a Day 17 decision, not a connector switch. See §4.6.

### 3.2 Connector contract

```python
class AlanConnector(Protocol):
    id: str                    # "gmail", "whatsapp", "m365", ...
    scopes: tuple[str, ...]
    def health(self, school_id: str) -> dict: ...
    def read(self, school_id: str, query: ConnectorQuery) -> ConnectorResult: ...
    def draft(self, school_id: str, draft: ConnectorDraft) -> ConnectorDraftResult: ...
    def send(self, school_id: str, payload: dict, *, approval_id: str) -> ConnectorSendResult: ...
    def handle_webhook(self, school_id: str, request: dict) -> ConnectorEvent: ...
```

- `read`/`draft` are allowed from Alan.
- `send` is only reachable from `_dispatch_side_effect` after
  `approval_actions` APPROVED/EXECUTED.
- Every connector call is tenant-scoped and audited.
- Tokens are encrypted at rest, per school; refresh tokens never leave the
  connector vault; no tokens in logs or model prompts.

### 3.3 Connector accounts

```sql
CREATE TABLE IF NOT EXISTS connector_accounts (
    account_id      BIGSERIAL PRIMARY KEY,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    connector       VARCHAR(32) NOT NULL,
    external_account VARCHAR(128),
    scopes          JSONB NOT NULL DEFAULT '[]'::jsonb,
    token_ref       VARCHAR(128) NOT NULL, -- vault/KMS reference, not a token
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    last_sync_at    TIMESTAMPTZ,
    created_by      VARCHAR(128) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT connector_accounts_status_check CHECK (
        status IN ('ACTIVE','EXPIRED','REVOKED','ERROR'))
);
CREATE UNIQUE INDEX IF NOT EXISTS connector_accounts_uidx
    ON connector_accounts (school_id, connector, external_account);
```

- `token_ref` points to an encrypted secret in the connector vault, not the
  secret itself.
- OAuth state/nonce/PKCE; webhook signature verification; replay guard.
- Per-connector rate limits and backoff.
- Connector health in `/health` and the Overview.

### 3.4 Inbound → Alan

- Gmail/WhatsApp/Teams events are normalized into `connector_events`.
- Alan can create a **brief card**: “3 parent emails, 2 fee queries, 1 safeguarding
  keyword.”
- Alan can draft replies; it cannot auto-reply.
- PII scrub before model input; no parent phone/EID in logs.
- Deduplication by message ID/hash; no double briefs.

### 3.5 Outbound → approval

- Alan creates a draft in Gmail/Outlook/WhatsApp template.
- The draft is shown in chat with recipient, subject, body, evidence.
- “Stage send” creates an `approval_actions` row.
- Human approves; `action_outbox` sends; idempotency key prevents duplicates.
- Failures are visible; retry is explicit.
- No connector send from chat or voice without approval.

### 3.6 Connector tools in Alan

```
connector.gmail.search
connector.gmail.thread
connector.gmail.draft
connector.gmail.send          (approval only)
connector.whatsapp.inbox
connector.whatsapp.draft
connector.whatsapp.send       (approval only)
connector.calendar.events
connector.calendar.create     (approval only)
connector.teams.channels
connector.teams.messages
connector.teams.reply_draft   (draft only)
connector.teams.meeting_brief
connector.teams.meeting_notes
connector.drive.list
connector.drive.read
connector.drive.upload        (approval only)
connector.health
connector.accounts
```

Every Teams call is per staff member: the connection belongs to the person who
consented, never to the school mailbox.

Every tool returns evidence with source, message ID, timestamp and a PII-safe
summary.

---

## 4. Voice

### 4.1 What the front staff actually gets

Three modes, in order of v1 priority:

1. **Push-to-talk (v1, must)**
   - Hold a button (or Space) and speak; release to send.
   - Alan answers with streaming voice + transcript in chat.
   - Works while the user is on a headset/phone call; explicit mic indicator.
   - Barge-in: start talking to interrupt.
   - Text fallback always available.

2. **Hands-free / wake word (v1, must — Day 20)**
   - “Hey Alan” or VAD-based turn detection.
   - Mute button; no always-on by default.
   - Useful when typing is impossible.

3. **Call assist / whisper (v1, must — Day 20)**
   - User explicitly starts “Call assist.”
   - Alan transcribes the user's side of the call (and optionally call audio
     with consent), shows suggested answers, policy citations and next steps in
     chat.
   - No TTS unless asked; no recording saved by default; visible indicator.
   - This is the “assist me while I’m on a call” mode, not a covert recorder.

**Phone line (v2, not in the 25-day slice):** Twilio Programmable Voice /
Media Streams or a SIP trunk lets a parent call Alan. This needs telephony
compliance, recording consent, number provisioning and a separate runbook. Not
in the January plugin slice.

### 4.2 Voice architecture

```text
Browser plugin
  getUserMedia / AudioWorklet / WebRTC
        │
        ▼
LiveKit room (WebRTC SFU)  ←→  Pipecat voice agent
                                 ├─ Silero VAD / turn detection
                                 ├─ streaming ASR (Deepgram / AssemblyAI /
                                 │   faster-whisper self-hosted)
                                 ├─ Alan Core (same orchestrator/tools)
                                 └─ streaming TTS (ElevenLabs / Cartesia /
                                     OpenAI / Piper self-hosted)
        │
        ▼
Chat transcript + voice events + tool approvals
```

Provider options:

- **LiveKit** — WebRTC rooms, self-hostable, good for plugin + mobile.
- **Pipecat** — voice-agent orchestration (STT → LLM → TTS, interruptions,
  VAD, tool calls).
- **Daily** — WebRTC rooms, hosted; alternative to LiveKit.
- **Twilio Media Streams** — phone calls (v2).
- **Deepgram / AssemblyAI** — streaming ASR.
- **faster-whisper** — self-hosted ASR, good for sovereignty.
- **ElevenLabs / Cartesia / OpenAI TTS** — natural voices.
- **Piper** — self-hosted TTS, offline-friendly.
- **Silero VAD** — voice activity detection.
- **OpenAI Realtime / Gemini Live** — optional all-in-one low-latency voice;
  only if the school's data policy allows external inference.

**Default for production/sovereignty:** LiveKit + Pipecat + faster-whisper +
Piper + Silero VAD, self-hosted. **Stage-fast option:** LiveKit + Deepgram +
ElevenLabs/OpenAI, if the school permits. `MSOE_LLM_EXTERNAL=off` disables cloud
voice providers; text remains.

### 4.3 Voice behavior rules

- Voice answers are shorter than text: 1–3 sentences, then “I put the details
  in the chat.”
- Numbers are read back exactly; no estimated numbers.
- Policy citations are spoken as “the inclusion policy, clause 4” and linked in
  chat.
- Voice can **stage** an approval but cannot **approve** it. Approval is a
  click/typed action in the approval inbox.
- Voice never reads parent phone numbers, EIDs, or full student records aloud.
- Interruptions/barge-in supported; “stop” cancels TTS and the run.
- Arabic/English; accent/noise tolerance; fallback to text.
- No voice biometrics, no speaker identification, no emotion inference.

### 4.4 Voice privacy and consent

- Mic indicator always visible; mute is one tap.
- First use: consent screen explaining transcription, retention, and that the
  assistant does not record by default.
- “Call assist” requires explicit consent if call audio is captured.
- Transcripts stored with the thread; retention per school policy; redact PII
  from logs.
- No covert recording; no always-on listening without an explicit mode.
- UAE PDPL/DPIA addendum for voice; data residency per voice provider.

### 4.5 Voice data model

```sql
CREATE TABLE IF NOT EXISTS voice_sessions (
    voice_id       VARCHAR(24) PRIMARY KEY,
    school_id      VARCHAR(64) NOT NULL DEFAULT 'default',
    thread_id      VARCHAR(24) REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
    mode           VARCHAR(16) NOT NULL DEFAULT 'push_to_talk',
    provider       VARCHAR(32) NOT NULL,
    status         VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    started_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at       TIMESTAMPTZ,
    transcript     JSONB NOT NULL DEFAULT '[]'::jsonb,
    consent        JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT voice_sessions_mode_check CHECK (
        mode IN ('push_to_talk','hands_free','call_assist','phone')),
    CONSTRAINT voice_sessions_status_check CHECK (
        status IN ('ACTIVE','ENDED','FAILED'))
);
```

No raw audio stored by default; only transcript + optional user-approved
recording reference.

---

### 4.6 Meeting participation — deferred

Founder decision 2026-11-13: Alan does **not** join live Teams meetings in the
25-day slice. An MCP tool call reads meeting metadata and posts messages; live
participation is real-time media (Bot Framework + Graph Communications, or a
hosted meeting-bot provider), which is a separate build.

What ships instead, on Day 17:

- a meeting **brief** before the meeting (agenda, attendees, related risk or
  approval items, all evidence-linked);
- **notes and actions** from a transcript the organiser shares or exports;
- a **staged follow-up message** (channel or chat) that a human sends with one
  click.

A live meeting bot stays in "Later" and needs its own scope, vendor/tenant
approval and a separate gate.

## 5. Plugin UI additions

### 5.1 Alan tab

- Composer has a **mic button**: click to start push-to-talk; hold Space when
  focused.
- Voice state: Listening / Thinking / Speaking / Muted.
- Transcript appears as a normal chat message with a small waveform icon.
- “Call assist” toggle in the header; consent modal; indicator.
- TTS mute; output device; language.
- “Read this answer” button on any assistant message.

### 5.2 Overview

- **Connector health tile**: Gmail, Calendar, Teams, WhatsApp, SIS, portal —
  per person, with `FIXTURE / PROVEN / BLOCKED / ERROR` and the exact missing
  input (never a generic "failed").
- **Inbox tile**: unread parent/staff messages, drafts, approvals.
- **Voice minutes** (optional) and “last call assist” summary.
- Worklog includes voice-originated runs.

### 5.3 Settings

- Connectors: per-person connect/revoke for Gmail, Calendar, Teams, WhatsApp;
  `token_ref` only, never a token; health re-check after consent.
- Voice: provider, language, voice, push-to-talk/hands-free, consent.
- Templates: `PPT-TEMPLATE.md`, sample PPTX, DOC/XLSX/PDF specs, version and
  activate/rollback.
- Memory: language/tone/format prefs, list/edit/forget.

### 5.4 Teams and meeting cards

- **Connector health** shows Teams separately from Microsoft 365 mail: consent
  can exist for one and not the other.
- **Staged message card**: channel/chat, body, evidence, "Nothing sent yet",
  one **Approve & send** action for a permitted user.
- **Meeting brief card**: agenda, attendees, related risk/approval items, each
  linked to evidence.
- **Meeting notes card**: from a transcript the organiser shares; actions are
  proposals, never assignments.
- No join button in the 25-day slice (§4.6).

### 5.5 Chat surfaces (shared with PLAN §11)

- Thread list + transcript + evidence rail + composer; `aria-live` on new
  messages and run status.
- Evidence pills: clause id, graph path, row count, as-of,
  `policy_pack_version`; a refusal renders as a card, not a blank bubble.
- Approval and artifact cards live in the same transcript; a file opens by id.
- Voice button is always present; text fallback is never disabled.
- The same components render in `/plugin` and `/chat`; no host chrome in
  standalone and no Workbench tab in chat.

---

## 6. Where connectors and voice sit in the 25-day plan

The sequence is normative in `PLAN.md` §12. This section only fixes the
connector and voice days so the two documents cannot drift.

| Day | Connector / voice work | Gate |
|---|---|---|
| 2 | No new connector work — the per-person Composio seam is already built (ALAN-1.1) | — |
| 4 | Connector health tile in the Overview; inbox card in the brief | Health is per person; a missing account is visible, not silent |
| 7 | Portal co-sign card reuses connector evidence | Drift refuses by name |
| 14 | Per-person Gmail + Calendar: connect/revoke UI, `connector_accounts.person_id` | Each staff member connects their own; teacher mail is not school-wide |
| 15 | WhatsApp Business: inbound summary, template draft, approved send, receipts | Draft only; send via approval; curfew and consent |
| 16 | Teams via Composio: channel/chat read, staged messages, meeting brief | Send only after the human click; tenant consent recorded; no Azure app built |
| 17 | Teams depth + buffer: briefs, notes from a shared transcript, absorb slippage | Brief cites calendar/channel evidence; no live join (§4.6) |
| 18 | Host integration: iframe + signed launch for iSAMS/PowerSchool/Gibbon; extension fallback | Plugin runs in a mock host; role from the signed token; source stays closed |
| 19 | Push-to-talk streaming STT/TTS (LiveKit/Pipecat, self-hosted) | One round-trip; text fallback |
| 20 | Hands-free + call assist; consent screen; no recording by default | Suggestions only; voice cannot approve |
| 21 | Voice polish: barge-in, mute, Arabic, offline fallback | Degrades gracefully; transcript PII redacted |

## 7. Ships / later / not planned

### Ships in 25 days

- Per-person Gmail read/draft, Calendar read, **Teams** channel/chat read and
  **staged messages** (draft → one human click → outbox), **WhatsApp Business**
  inbound summary and approved templates.
- **Teams meeting brief + notes** from a transcript the organiser shares; no
  live join.
- Push-to-talk, hands-free and **call assist** with streaming STT/TTS and a
  transcript.
- Connector health, per-person connect/revoke, and one consent record per
  person.
- Closed-source host integration: iframe + signed launch, extension fallback,
  native module/LTI where the host supports it.

### Later

- Teams live meeting join (media bot or hosted provider), @mention listening,
  inbound telephony, always-on wake word, Microsoft 365 mail/Drive beyond what
  Composio exposes.

### Not planned

- Unofficial WhatsApp bridges, voice-only approvals, voice biometrics or emotion
  inference, autonomous sends, forking a school's SIS.

## 8. Acceptance (additions)

```bash
python3 -m pytest -q test_alan_connectors.py test_alan_voice.py
make test
make test-full
npm --prefix web test
npm --prefix web run build
make e2e-alan
```

Metrics:

- Gmail read/draft works in sandbox; no send without approval.
- WhatsApp webhook signature verified; no unofficial bridge.
- Calendar read works; create requires approval.
- Push-to-talk round-trip p95 first audio < 1.5s on stage; text fallback.
- Voice transcript PII redacted; no audio stored by default.
- Voice cannot approve; approval click only.
- Connector tokens never appear in logs/chat/model input.
- Cross-tenant connector/voice denied.
- All prior Alan acceptance metrics unchanged.

Evidence:

- `evidence/alan/alan-voice-result.json`
- `evidence/alan/alan-connectors.json`
- `evidence/alan/alan-voice.png`
- `evidence/alan/alan-inbox.png`
- `evidence/alan/alan-approval-voice.png`

---

## 9. Risks and controls

| Risk | Control |
|---|---|
| Voice latency | LiveKit/Pipecat, streaming ASR/TTS, short answers; p95 target. |
| Voice privacy | Push-to-talk default, visible mic, consent, no recording, PII redaction. |
| Voice approval bypass | Voice can stage only; approval click/typed. |
| Cloud voice residency | Self-hosted Pipecat/faster-whisper/Piper; cloud optional with DPA. |
| Connector token theft | Per-tenant encrypted vault, least scopes, revoke, no logs. |
| WhatsApp unofficial bridge | Official Cloud API only; template approval. |
| Gmail send risk | Draft default; send only approved outbox. |
| Connector noise | Inbox cards/briefs; no auto-reply. |
| 25-day scope | Push-to-talk, hands-free, call assist, Teams and per-person connectors all ship; telephony stays out. |
| Hermes parity trap | Capability parity only; curated school tools, no 764 plugins. |
| Plugin host variance | Iframe + signed session primary; extension/host bridge fallback. |
| Role mapping | Host role map + `role_source`; unmapped = least privilege. |

---

## 10. Final positioning

Alan is the **sovereign school agent**:

- **Sovereign** because the school owns the instance, data, policy, connectors
  and approval.
- **An agent** because he plans, routes to subagents, calls native tools, keeps
  memory, produces files, and reports his own work and ROI.
- **A plugin** because he lives inside the school's existing system, not as
  another destination website.
- **Grounded** because every answer uses the school database and real Ministry
  policies, and every external action waits for a human.

**Closing line:**

> “The Agent who handles your school’s most repetitive tasks, backed by your
> database so it doesn’t hallucinate, and grounded in real Ministry of Education
> policies.”

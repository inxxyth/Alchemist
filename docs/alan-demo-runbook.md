# Alan Day 24 demo runbook

**Scope:** the 20-minute Alan demo on the synthetic stage laptop. It runs
offline, with the synthetic host, and never sends an email, WhatsApp message,
Teams message or portal submission. Every external action remains
`PENDING_HUMAN_APPROVAL` until a named human uses the approval API.

This runbook is the Day 24 companion to `docs/STAGE-RUNBOOK.md`; it does not
replace it. The stage runbook remains the source for the original Agent /
portal beats.

---

## 0. Non-negotiables on stage

- **No write without approval.** The approval inbox is the only execution
  path; the replay-safe outbox follows it.
- **Evidence or refusal.** A missing roster/policy/graph row is a typed
  `NO_EVIDENCE`, never a guessed number or clause.
- **No real PII or secrets.** The demo seed is synthetic (`@example.test`,
  reserved 500-prefix numbers, `ALAN-DEMO-*` ids). Never paste a real parent
  contact, EID, token or API key into chat, the runbook or a screenshot.
- **Curfew.** Routine parent messages are held 20:00–07:00 GST. The approval
  API returns `CURFEW_ACTIVE`; `force` cannot bypass it. Only
  `URGENT_COMPLIANCE` passes and the bypass is audited.
- **Voice.** No audio is stored and no recording is accepted. The fixture
  transcript and browser speech are what is proven; voice can never approve.

---

## 1. Start and health

```bash
make demo-fast
curl -s http://127.0.0.1:8000/health | python3 -m json.tool | head -20
```

Expect `"status": "healthy"`, `graph.backend` `neo4j` (or `python` after a
Neo4j outage — both are valid), and `offline.active: true`.

After a code change, rebuild the API image; the repo is baked into the image,
not mounted:

```bash
podman build -t msoe-api:latest . && podman rm -f msoe_api && make demo-fast
```

After a web change, rebuild `web/dist` (the API container mounts it read-only):

```bash
npm --prefix web run build
```

Open **<http://127.0.0.1:8000/app/>** and sign in with the demo service key
`demo-api-key-2026` (the value printed as `MSOE_API_KEYS` in
`docker-compose.yml`).

---

## 2. Seed and reset

The seed is synthetic, idempotent, additive and tenant-scoped. It creates six
`ALAN-DEMO-*` students (Grades 7–12), a Grade 7 three-day absence ladder, a
Grade 8 SEN attendance exemption, a Grade 9 clinic episode with a signed
medication consent and an allergy, two grading submissions, six timetable
slots, a sports event with two blocked entries, connector fixture state, three
pending approvals and one ended voice fixture. It never creates an outbox row.

```bash
make alan-seed            # python3 scripts/seed_alan_demo.py --school-id default --reset
```

`--reset` removes only `ALAN-DEMO-*` rows for that tenant, before re-seeding.
It never drops a table and never touches another school. Re-running without
`--reset` is a no-op for rows that already exist.

Check the seed summary (no secrets, no real data):

```bash
python3 scripts/seed_alan_demo.py --school-id default | python3 -m json.tool | head -40
```

Expected counts: students 6, attendance 3, SEN 1, clinic episodes 1, grading
submissions 2, timetable slots 6, sports entries 3, approvals 3, outbox 0,
voice 1. The `policy_pack_version` is a `sha256:` value.

---

## 3. The 20-minute path

### 3.1 Overview (2 minutes)

Open `/app/plugin`. The Overview is the landing tab: tiles, the morning brief,
workflow charts, approvals and ROI. Every number on a card is a row count or a
named missing input; there is no placeholder number. Open the **Alan** tab and
start a new conversation.

### 3.2 Roster, attendance and policy (5 minutes)

Ask these exactly:

| Beat | Prompt | Expected |
|---|---|---|
| Roster | `How many students are in Grade 7?` | A count, a `students` roster pill, and the loaded `policy_pack_version` (pack sha256). |
| Attendance | `Which students are at Day 3 on the attendance ladder in Grade 7?` | An `attendance_logs` pill with effective days, stage and the policy clause. On the clean test tenant the case is `ALAN-DEMO-0701` at `DAY_3_FIRST_WARNING`; the live demo tenant may show a higher existing case, and the pill is still the source. |
| Policy | `What does policy say about chronic absence?` | A clause block and pill with `clause_id`, clause number and `policy_pack_version`. |
| Graph | `Show the evidence path for chronic absence` | A graph pill with `Student→RiskFlag→Standard→Policy`, a clause id and the pack version. |
| Refusal | `What is our carbon footprint?` | `REFUSED / NO_EVIDENCE`; no invented number, no `[ACT]` write. |

Say the line: *“It answers from the roster and the loaded pack, and it refuses
rather than invent a number.”*

### 3.3 Arabic (3 minutes)

Switch to Arabic, then ask:

| Beat | Prompt | Expected |
|---|---|---|
| Arabic roster | `كم عدد الطلاب في الصف ٩؟` | A grounded Grade 9 count with an Arabic/RTL layout and a roster pill. |
| Arabic policy | `ما هي سياسة الغياب المزمن؟` | A clause block and pill; the shipped pack has no Arabic clause title, so the explicit “Arabic title not in pack” marker is shown — no translation is invented. |
| Arabic refusal | `ما هي بصمتنا الكربونية؟` | A localized typed `NO_EVIDENCE` refusal. |

The layout is RTL across the plugin, chat, evidence rail and artifact viewer.
No horizontal scroll at 360 px.

### 3.4 Clinic, grading and SEN (3 minutes)

Use the Workbench pages or the read-only API cards:

- **Clinic:** `/app/clinic` → the Grade 9 synthetic episode. Show the allergy
  (penicillin), the signed paracetamol consent, the coded episode and the
  absence of a diagnosis. The medication check passes only because consent and
  allergy gates are real.
- **Grading:** `/app/grading` or `GET /api/v1/chat/grading/moderation`. Two
  submissions: one clean `DRAFT`, one `NEEDS_REVIEW`. Publish is two-key and
  Alan exposes no publish control.
- **SEN:** `GET /api/v1/chat/sen/binder?grade_level=8`. One profile, an
  evidence hash and the overdue IEP gap. No write.

### 3.5 Timetable, sports and campaign preview (3 minutes)

- **Timetable:** `POST /api/v1/chat/timetable/repair` with
  `{"day_of_week":1,"absent_teacher_refs":["ALAN-T-01"],"term":"TERM-1"}`.
  Expect 100% statutory minutes, one cover assignment, no double-booking and
  `save_clicked: false`.
- **Sports:** `GET /api/v1/chat/sports/team-sheet?event_id=<id>`. The seeded
  event has three entries: one cleared, one blocked on missing sports consent,
  one blocked on the open clinic return-to-play hold. The sheet is not ready.
- **Campaign preview:** `POST /api/v1/plugin/campaigns/preview` for a Grade 7
  family circular. Show masked recipients, per-language counts, explicit skips
  and the plan version. The preview writes zero approval and zero outbox rows.

### 3.6 WhatsApp, Teams, memory and connectors (3 minutes)

- **WhatsApp draft:** `GET /api/v1/plugin/whatsapp/preview?student_id=<id>`.
  The Day 3 template draft, the consent state, and the explicit
  `TRANSPORT_NOT_CONFIGURED` blocker. No send.
- **Teams draft:** `GET /api/v1/plugin/teams/preview?channel_id=chan-synthetic-leadership&body=...`.
  A `DRAFT` with `nothing_sent: true`, zero approval/outbox rows. Live Composio
  is `BLOCKED`/`FIXTURE`; the exact missing input is `COMPOSIO_API_KEY` or
  `MSOE_COMPOSIO_MCP_URL`.
- **Memory:** the API is `/api/v1/chat/memory`; it stores only `language`,
  `tone`, `report_format`, `slides` and `voice_locale`, scoped by school and
  person. **There is no visual settings drawer in this build** — use the API
  or the operator path, not a UI claim.
- **Connectors:** `/api/v1/plugin/connectors` shows the per-person Teams
  fixture active, Gmail revoked, and the exact missing input. No token value is
  returned.

### 3.7 The human gate (2 minutes)

Open `/app/approvals`. The seed leaves exactly three pending approvals
(`ACT-DEMO-PARENT`, `ACT-DEMO-CAMP`, `ACT-DEMO-GRADE`). Show the readiness
checks and the evidence. Do **not** execute a routine parent message during the
20:00–07:00 GST curfew; the correct result is `409 CURFEW_ACTIVE` and the
approval stays pending. If the demo is outside the window, a human may execute
the seeded parent approval and show the outbox result; that is an explicit
human action, not an Alan action.

---

## 4. Voice fixture and BLOCKED live inputs

The proven voice path is the fixture transcript
`“How many students are in Grade 8?”` through the real chat spine, with local
browser speech and no audio stored. The live LiveKit/Pipecat stack is
**BLOCKED** on:

- `MSOE_VOICE_LIVEKIT_URL`
- `MSOE_VOICE_STT_MODEL`
- `MSOE_VOICE_WAKE_MODEL` (hands-free)
- `MSOE_VOICE_TTS_VOICE` (self-hosted TTS)

Do not claim a live voice provider. Voice can stage and suggest, never approve,
and the text composer stays enabled throughout.

Other live inputs that remain `BLOCKED`/`FIXTURE` in this demo:

- `COMPOSIO_API_KEY` or `MSOE_COMPOSIO_MCP_URL` for Gmail, Calendar and Teams.
- `MSOE_WHATSAPP_TOKEN` and `MSOE_WHATSAPP_PHONE_NUMBER_ID` for WhatsApp sends.
- A real school/portal test tenant for any live portal path; the sinker stays
  prepare/readback/stage only.

---

## 5. Front-office decision (Day 23 open issue)

The plan gives front office attendance outreach and the family inbox. The
narrow, already-existing route is the two **read-only chat cards**:

- `GET /api/v1/chat/attendance/outreach` (requires `chat`)
- `GET /api/v1/chat/families/digests` (requires `chat`)

Front office does **not** get `/api/v1/attendance` (requires `approvals`) or
`/api/v1/families/` (requires `compliance`). It also never gets clinic detail,
fees, approvals, audit or the executive co-pilot. There is no separate
front-office UI claim in this demo; the cards are the narrow route. No
permission was widened.

---

## 6. Policy import (operator path)

A reviewed circular is imported with the operator library, not a CLI or HTTP
endpoint:

```python
import policy_pack
policy_pack.import_circular(
    "policy_vault",
    path="/path/to/reviewed-circular.md",
    reviewer="compliance-officer",
    note="Reviewed against the 2026 circular.",
)
```

The import records the reviewer, note, clauses and before/after
`policy_pack_version` in `policy_vault/CHANGELOG.jsonl`. There is no runtime web
fetch and no invented clause. Use `python3 scripts/...` only if a reviewed
wrapper is added later; do not invent a command.

---

## 7. Recovery

| Symptom | Do this |
|---|---|
| API/Postgres/Neo4j down | `make demo-fast`; if it still fails, `podman ps` and stop the conflicting container. Record an environment failure, not a product failure. |
| API unhealthy after a code change | `podman build -t msoe-api:latest . && podman rm -f msoe_api && make demo-fast`. |
| Neo4j down / `graph.backend: python` | Nothing. The SQL fallback serves the same four-hop path; the graph prompt still cites a clause. |
| Graph prompt refuses | Check `/health` and the graph pill. A missing path is `NO_EVIDENCE`; do not invent one. |
| Teams/Gmail/Calendar `BLOCKED` or `FIXTURE` | Expected without a Composio session. Name the missing env input; do not claim a live send. |
| WhatsApp `TRANSPORT_NOT_CONFIGURED` | Expected without Meta credentials. The draft is still evidence-backed; nothing is sent. |
| Approval returns `409 CURFEW_ACTIVE` | Correct. It is the 20:00–07:00 GST hold; wait until 07:00 or use a non-curfew beat. Do not tick Force. |
| Seed looks duplicated | Re-run `make alan-seed`; it is idempotent. Use `--reset` only for the seeded tenant. |
| SPA blank/old build | `npm --prefix web run build`, then hard-refresh. |
| Playwright fails | `make e2e-alan`; use the log in `evidence/alan/playwright-alan-day24.log`. |

---

## 8. Responsive checks

The performance spec proves all three widths with zero horizontal overflow:

```bash
cd web && npx playwright test e2e/day24-performance.spec.ts
```

- Desktop **1440×900**
- iPad **1024×768**
- Narrow **360×800** (embedded panel minimum)

The spec writes `evidence/alan/day24-performance.json` with the measured first
paint. Do not quote a different number.

---

## 9. Evidence and verification

```bash
make alan-seed
make alan-golden                 # writes evidence/alan/day24-golden-prompts.json
cd web && npx playwright test e2e/day24-performance.spec.ts
make e2e-alan                    # full ALAN browser set
make test                        # core Python + live API
npm --prefix web test
npm --prefix web run build
git diff --check
```

The golden runner writes exactly 20 prompts, the pass rate, the ungrounded
count, p95 turn time, first chat event and the plugin paint. A failed prompt
names the workflow, actual value and evidence. The gate is **≥19/20 correct
and 0 ungrounded numbers**; the prompt runner must also show zero approval and
zero outbox delta.

Evidence files:

- `evidence/alan/day24-golden-prompts.json`
- `evidence/alan/day24-performance.json`
- `evidence/alan/day24-gate.json`
- `evidence/alan/playwright-alan-day24.log`

Never commit a screenshot, log or evidence file containing a token, API key,
real parent contact, EID or student record.

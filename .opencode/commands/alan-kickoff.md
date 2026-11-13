---
description: Start Alan Day 1 from the official kickoff prompt, with the pre-Day-1 gate enforced.
agent: alan-lead
---

Start **Alan Day 1 only**. Do not start Day 2–10.

## Read first, in this order

1. `AGENTS.md`
2. `opencode/opencode.md`
3. `opencode/agent/README.md`
4. `docs/planning/alan/README.md` — index, locked decisions, open inputs
5. `docs/planning/alan/BASELINE.md` — the recorded green baseline
6. `docs/planning/alan/KICKOFF.md` — the Day 1 instruction
7. `docs/planning/alan/PLAN.md`
8. `docs/planning/alan/CONNECTORS-VOICE.md` — normative addendum; wins on conflict

If any normative file is missing, return `BLOCKED` and name it. Do **not** fall
back to `scratch/`; those copies are gitignored and not normative.

## Pre-flight gate (stop if any fails)

```bash
git status --porcelain          # must be empty
git branch --show-current       # must be alan-v1
git log --oneline -3
```

- `alan-v1` already exists. **Do not recreate, reset or force it.**
- Re-run the baseline before writing code:
  `make demo-fast`, `make test`, `npm --prefix web test`,
  `npm --prefix web run build`, `python3 -m pytest --collect-only -q | tail -1`,
  `git diff --check`.
- Compare against `BASELINE.md`: 179 pytest passed, 14/14 live API,
  `test-full` 10 writeback + 5 sync, 45 web tests, 362 collected.
- If the baseline differs and is red, stop and report the exact diff. Do not
  "fix" unrelated tests.

## Day 1 scope (from `KICKOFF.md`)

1. Confirm the plan is normative (already committed in ALAN-0 — do not re-copy).
2. Add the Day 1 schema in `schema.sql` **and** `alan/ddl.py`; apply twice.
3. Create the `alan/` module skeletons listed in the kickoff.
4. Artifact spike: DOCX, XLSX, PPTX, PDF render and reopen; record bytes and
   SHA-256 in `evidence/alan/spike/`.
5. Plugin shell: `/plugin` with Overview + Alan tabs, `/chat` placeholder;
   reuse `Ui.tsx`; no new UI library; existing routes intact.
6. Connector/voice spikes: fixture or `BLOCKED` with the exact missing input.
7. `alan/tool_manifest.py` with permission/effect/evidence per service.
8. Verification and the exact Day 1 report.

## Non-negotiables

- Alan reads, explains, renders and proposes. **No write tool. No approval
  execution. No direct email/WhatsApp/portal send.**
- No real student data, parent contacts, EIDs, clinic detail or secrets in code,
  tests, fixtures, screenshots, logs or prompts.
- Additive DDL only. No `DROP`, no destructive rewrite.
- Tenant isolation from the authenticated session, never the body.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals` or `/attendance`.
- No new microservice or container on Day 1.
- Never commit `my-video/`, `scratch/`, `.env*` or generated artifacts outside
  `evidence/alan/`.

## Commit shape

Small commits, in this order:

1. `feat(alan): day 1 schema and permissions`
2. `feat(alan): artifact stack and templates`
3. `feat(alan): plugin shell and design tokens`
4. `feat(alan): connector and voice spike seams`
5. `feat(alan): tool parity manifest and tests`

## Return exactly

```text
MILESTONE: ALAN-1 / Day 1
BRANCH: alan-v1
TASKS DONE:
  - ...
FILES CHANGED:
  - ...
TESTS (exact commands + outputs):
  - ...
SCHEMA:
  - applied twice: yes/no
  - tables created: ...
ARTIFACTS:
  - DOCX: ... bytes ... sha256 ...
  - XLSX: ...
  - PPTX: ...
  - PDF: ...
PLUGIN:
  - /plugin renders: yes/no
  - existing routes intact: yes/no
CONNECTORS:
  - Gmail: proven / fixture / BLOCKED (reason)
  - WhatsApp: fixture / BLOCKED
  - Calendar: fixture / BLOCKED
VOICE:
  - push-to-talk: proven / BLOCKED (reason)
DECISIONS I MADE:
  - ...
BLOCKERS / INPUTS NEEDED:
  - ...
DAY 1 GATE: PASS / FAIL
NEXT (Day 2, not started): ...
```

Stop immediately if the baseline is red, a secret or real PII appears, a
migration would be destructive, or a required input cannot be replaced by a
fixture. Do not proceed to Day 2.

# Alan — planning home

**Status:** plan final. Branch `alan-v1` cut from a clean `grading-v1`.
**Day 1 has not started.** Start it with `/alan-kickoff`.
**Owner:** founder.

Alan is the **sovereign agent** for a school; Alchemist is the authoritative
engine for school facts, policy, evidence, approvals and writes. Alan reads,
explains, renders and proposes. It never writes, sends, submits or approves.

---

## Documents in this folder

| File | Role |
|---|---|
| `README.md` | This index, locked decisions, gates and open inputs |
| `PLAN.md` | Product plan: plugin shape, roles, artifacts, memory, APIs, 10-day slice |
| `CONNECTORS-VOICE.md` | **Normative addendum.** Sovereign-agent definition, Gmail/Microsoft/WhatsApp/Calendar/Drive connectors, push-to-talk. **Wins on conflict with `PLAN.md`.** |
| `KICKOFF.md` | The official Day 1 instruction. Scoped to Day 1 only; do not start Day 2. |
| `REVIEW-PROMPT.md` | Adversarial review prompt for a frontier model before Day 1 |
| `BASELINE.md` | Recorded pre-Day-1 baseline: exact commands, counts, environment state |
| `REPO-CONTEXT-PACK.md` | Ground-truth repo context for a model that cannot see the code |
| `ORACLE-PROMPT.md` | Copy-paste review prompt for a chat-only frontier model |
| `ORACLE-BRIEF.md` | **Frozen, corrected execution brief** from the oracle review — the instruction the executor follows |

Local plans under the founder's gitignored `scratch/` are **not normative** and
must not be assumed present.

---

## Locked decisions (do not reopen)

1. **Plugin, not a website.** Embedded iframe/panel launched from the school
   system with a signed host assertion. `/chat` is the standalone default;
   `/plugin` is the embedded shell. Both share components.
2. **Name:** product **Alan**, company **Alchemist**.
3. **Default screen:** Overview (work done, briefs, infographics, approvals,
   files, ROI) plus an Alan chat tab.
4. **Every service is a native Alan tool.** No orphan service without a tool
   entry, permission, effect and evidence contract.
5. **Artifacts:** DOCX, XLSX, PPTX, PDF, each driven by a persistent
   `TEMPLATE.md` plus an optional sample file.
6. **Timetable:** generate only for Headmaster/Principal/VP/admin. Teachers get
   self-view. Front office is restricted.
7. **Sports:** team sheets only in v1. No certificates, fixtures or brackets.
8. **Front office** is a separate `front_office` permission and route; least
   privilege.
9. **Portal:** live 1Password login or manual login via the browser harness.
   Alan automates and stages; no submit without approval.
10. **Host role** comes from the host's signed launch assertion / OIDC /
    introspection — never from a client-supplied role or `school_id`.
11. **Write rule:** Alan reads, explains, renders and proposes. A named human
    approval is the only write gate.
12. **Connectors:** Gmail, Microsoft 365, WhatsApp Business Cloud, Calendar,
    Drive. Read/draft by default; send only through the existing approval gate.
    No unofficial WhatsApp bridge.
13. **Voice:** push-to-talk in the slice; hands-free and call-assist are thin;
    inbound telephony is cut. Voice can stage, never approve.
14. **Timeline:** 10 working days, **20 Dec cut line**, **7 Jan hard freeze**.

---

## Day 1 gate

Alan exists as a working seam when all of these are true:

- [ ] normative plan committed (done in ALAN-0)
- [ ] baseline green (`BASELINE.md`) and re-verified on Day 1
- [ ] `alan/` schema + API skeleton in place, additive DDL, applied twice
- [ ] artifact stack renders DOCX, XLSX, PPTX, PDF and reopens each
- [ ] plugin shell renders `/plugin` with Overview + Alan tabs; existing routes intact
- [ ] connector/voice spikes proven **or** recorded `BLOCKED` with a fixture fallback
- [ ] `alan/tool_manifest.py` lists every service with permission/effect/evidence
- [ ] no new approval or outbox row created by Day 1 work

Do not start Day 2 until the founder reviews this gate.

---

## Non-negotiables for every Alan commit

- No write tool in `alan/` or `agent/`; tools are `read` or `propose`.
- No direct email/WhatsApp/portal send; use `mail_transport.deliver(...,
  approval_id=...)` or the approved WhatsApp dispatch.
- No approval execution from Alan.
- No invented student fact, policy clause, count or graph path → `NO_EVIDENCE`.
- Tenant isolation from the authenticated session, never from the body.
- PII scrub and curfew on every outbound message.
- Additive DDL only. No `DROP`.
- `MSOE_LLM_EXTERNAL=off` must keep working.
- Audit every decision and side effect.
- No new microservice or container on Day 1.
- Never commit `my-video/`, `scratch/`, `.env*`, secrets or real student data.

---

## Open inputs (needed before the relevant day, not before Day 1)

| Input | Needed for | If missing |
|---|---|---|
| Gmail sandbox credentials | connector spike (Day 1) | record `BLOCKED`, use fixture |
| WhatsApp template names approved in Meta | live templates | code sends staged name; demo uses fixture |
| LiveKit/Pipecat local stack | voice spike | record `BLOCKED`, keep text fallback |
| Host launch secret for the demo SIS | embedded plugin | signed synthetic launch fixture |
| 1Password service account | portal harness | manual login path |
| Portal snapshots | sinker | existing `fixtures/portals/*.html` |

---

## Start

```bash
git status                 # must be clean
git branch --show-current  # alan-v1
```

Then run `/alan-kickoff`. It reads `KICKOFF.md`, enforces the Day 1 gate, and
stops before Day 2.

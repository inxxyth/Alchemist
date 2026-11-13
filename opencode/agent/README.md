# Alan agent roster

**9 agents: 1 primary orchestrator + 8 specialists.** The canonical definitions
live in this folder. OpenCode discovers synced copies under
`.opencode/agents/`.

Read `opencode/opencode.md` first. These agents all assume its invariants.

---

## Roster

| Agent | Mode | Owns | Use when | Must not |
|---|---|---|---|---|
| **`alan-lead`** | primary | Plan, delegation, integration, release gate | Every session | Skip verification or rubber-stamp a specialist |
| **`alan-explorer`** | subagent | Read-only codebase reconnaissance | The area is unknown or the blast radius is unclear | Edit files, run mutating commands, propose a design without evidence |
| **`alan-domain`** | subagent | Attendance, clinic, grading, family, messaging, approvals, policy | A domain behavior or service changes | Bypass the approval gate or add a write tool |
| **`alan-connectors`** | subagent | SIS/LMS connectors, host adapters, manifests, SSO, sync, transports | A connector, host, manifest or transport changes | Hardcode a secret or a host name |
| **`alan-knowledge`** | subagent | Knowledge graph, policy pack, evidence contracts, grounding | Graph/policy/evidence/LLM behavior changes | Invent a clause, count or student fact |
| **`alan-ui`** | subagent | React/TypeScript SPA, plugin shell, accessibility, RTL | A page, component, API client or visual flow changes | Add a UI library or break existing routes |
| **`alan-reviewer`** | subagent | Adversarial read-only review | After implementation, before QA/commit | Edit code or soften a finding |
| **`alan-qa`** | subagent | Verification matrix, reproduction, release verdict | Before every commit/release | “Fix” unrelated failures or claim a green gate without commands |
| **`alan-docs`** | subagent | Operator docs, architecture notes, ledger, handoff | Contracts, env vars, operations or behavior change | Edit product code or claim unverified behavior |

---

## When to use which

### Default flow

```text
alan-lead
  ├─ alan-explorer      (only if the map is unknown)
  ├─ alan-domain        (service behavior)
  ├─ alan-connectors    (SIS/transport)
  ├─ alan-knowledge     (graph/policy/evidence)
  └─ alan-ui            (frontend)
        ↓
  alan-reviewer         (security/guardrail review)
        ↓
  alan-qa               (verification matrix)
        ↓
  alan-lead             (integrate, commit, report)
```

`alan-docs` runs whenever behavior, contracts, env vars or operations changed.

### Decision rules

- **Unknown codebase area** → `alan-explorer` first.
- **Approval/outbox/audit path touched** → `alan-domain` + `alan-reviewer`.
- **Schema or migration** → `alan-domain` + `alan-reviewer` + `alan-qa`.
- **SIS/host/manifest/SSO/sync** → `alan-connectors`.
- **Neo4j/policy/evidence/refusal** → `alan-knowledge`.
- **`web/**` change** → `alan-ui`.
- **Any change before commit** → `alan-reviewer` then `alan-qa`.
- **Release/handoff** → `alan-docs` + `alan-lead`.

Do not launch two specialists on the same files in parallel unless they are
independent and the lead has partitioned the files.

---

## Handoff protocol

### Lead → specialist brief

Use `opencode/templates/task-brief.md`. Every brief includes:

```text
GOAL:
NON-GOALS:
FILES / AREA:
ACCEPTANCE:
VERIFICATION:
CONSTRAINTS:
```

### Specialist → lead report

Every specialist returns:

```text
STATUS: DONE | BLOCKED | NEEDS-DECISION
WHAT CHANGED:
FILES:
TESTS RUN (exact commands + results):
EVIDENCE:
RISKS / OPEN QUESTIONS:
NEXT:
```

### Reviewer findings

Severity order, file:line references, and a concrete fix:

```text
P0 — approval bypass / data loss / tenant leak
P1 — correctness / security / missing test
P2 — maintainability / clarity
P3 — style
```

No finding without a file/line. No “looks fine” without naming the checks.

### QA verdict

Use `opencode/templates/verification-report.md`:

```text
VERDICT: PASS | FAIL | BLOCKED
COMMANDS:
RESULTS:
FAILURES:
ENVIRONMENT:
ARTIFACTS:
```

---

## Boundaries that apply to every agent

- No unapproved write.
- No direct email/WhatsApp/portal send.
- No write tool in `agent/`.
- No invented policy, count, clause or student fact.
- No real PII or secrets in code/tests/logs/artifacts.
- No destructive migration.
- No breaking existing routes.
- No committing `scratch/`, `.env`, `my-video/`, `web/node_modules/`,
  `web/dist/`.
- Preserve `MSOE_LLM_EXTERNAL=off`.
- Preserve tenant isolation and curfew/PII rules.

If a task cannot be completed within those boundaries, return `BLOCKED` with the
exact missing input or decision. Do not improvise a workaround that weakens a
guardrail.

---

## How to add or change an agent

1. Edit the canonical file in `opencode/agent/`.
2. Keep the frontmatter V2-valid (`description`, `mode`, `permissions`, optional
   `model`, `steps`, `color`; no V1 `permission`/`tools`/`maxSteps`).
3. Keep the body as the system prompt; it replaces the provider base prompt.
4. Update this README’s roster and decision rules.
5. Run `make opencode-sync`.
6. Run `make opencode-check`.
7. Use the agent on a small task before relying on it.

OpenCode discovers project agents from `.opencode/agents/`; the sync step copies
the canonical files there. Do not edit `.opencode/agents/` directly.

---

## Sync and validation

```bash
make opencode-sync     # opencode/agent + opencode/commands → .opencode/
make opencode-check    # frontmatter, JSON, and sync drift
```

If `opencode-check` reports drift, run `make opencode-sync` and re-check. If a
frontmatter field is rejected, fix the canonical file, not the copy.

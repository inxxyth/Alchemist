# Quiet Desk — Alan UI refresh

**Status:** post-freeze UI refresh on `alan-v1`. The annotated release tag
`v2.0-alan` remains at the freeze commit and is **not** moved by this work.
**Scope:** all 18 routes, the plugin shell, Overview, Chat and the Workbench.
**No API, approval, tenancy, PII or evidence contract changed.**

---

## 1. Why

The product was correct but too dense: 18 equal nav links, ~22 Overview blocks,
evidence repeated in messages and a permanent rail, raw `<code>` chips in
user-facing prose, and technical JSON on primary pages. A tired front-office or
teacher user had to read the whole system before finding the one thing that
needed them.

The refresh keeps every number and evidence row. It changes **what is primary**
and **what waits until asked**.

---

## 2. The system

### Warm paper, sage and ink

- Page `#F7F4EE`, surface `#FCFAF6`, ink `#1E2420`, muted `#6E756E`.
- Sage `#5E7A68` for primary actions and selected rows.
- Terracotta `#B8674B` only for attention/refusal.
- Gold `#C6A15B` only for pending.
- Warm charcoal dark mode; no blue accent on Alchemist surfaces.
- Hairline rules, 12–14 px radius, very soft shadow.
- Serif headings, sans body, 16 px base, 1.6 line-height.

### One question per screen

- **Overview:** what needs me today?
- **Chat:** ask, then see why.
- **Workbench:** where do I need to go?
- **Dashboard:** is anything wrong?
- **Agent:** what did the last run do?
- **Approvals:** what needs a decision?
- **Attendance / Clinic / Grading:** what is the queue and the next action?

### Simple / Expert

A topbar toggle, **in-memory only** (the security suite forbids browser storage).

- **Simple (default):** human labels, summaries, counts; technical detail folded.
- **Expert:** technical sections open, raw tool names, node IDs, hashes and JSON
  visible.
- Safety-critical state — refusal, approval, curfew, “nothing sent,” permission
  denied — is visible in both modes.

---

## 3. What changed

| Surface | Change |
|---|---|
| Shell | 18 flat links → four groups: Today, Work, Trust, Settings. Sidebar scrolls; 360 px uses an off-canvas drawer. |
| Overview | Four tiles → three priorities. Four chart cards → one sparkline + a short workflow list. 13 service cards grouped into Needs you / Operations / Channels. Repeated pack hash removed from the primary header. |
| Chat | Conversation is the centre pane; evidence sits beside it on desktop and below on narrow screens. Run ID removed from the status line. Duplicate guardrail copy removed from the header. |
| Dashboard | Six infrastructure tiles + tables → one status line, exceptions, approval queue, and a folded “System details.” |
| Approvals | Pending queue and rejected notes stay primary; audit is folded. |
| Attendance | Calendar and outreach ledger folded into sections. |
| Agent | Tool names and graph hops render as quiet tokens; raw node IDs are Expert-only. |
| Artifacts / Clinic / Attendance / Sinker / Templates / Connectors | `<code>` chips replaced with quiet tokens; hashes, selectors and scopes are no longer code blocks. |
| All pages | Warm palette, serif headings, calmer cards, 16 px body, no page-level horizontal scroll at 360 px. |

---

## 4. Invariants

- No write, send, approve or submit control was added.
- Approval is still the only execution path; the replay-safe outbox is unchanged.
- Evidence and refusals still carry clause id and `policy_pack_version`.
- Tenant and role still come from the signed session.
- No real PII, token or secret in the UI, tests, logs or screenshots.
- No new UI or chart library; system fonts only.
- Existing `data-testid` hooks remain; new ones were added for the quiet mode.

---

## 5. Verification

```bash
npm --prefix web test        # 255 passed
npm --prefix web run build   # 163.84 kB gzip (cap 200 kB)
make e2e-alan                # 48 passed
make test                    # 643 pytest + 14/14 live
git diff --check             # clean
```

`web/e2e/ui-quiet.spec.ts` proves:

- Simple is the default; Expert opens technical sections;
- no user-facing `<code>` remains on the primary surfaces;
- all 18 routes fit a 360 px panel without page-level horizontal scroll.

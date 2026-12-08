# G6 evidence bundle

Generated on 2026-11-01 from the running Podman stack. Reproduce with:

```bash
make evidence
```

## Browser path (Playwright)

`playwright.log` records the green run of
`web/e2e/gibbon-dashboard.spec.ts`, which:

1. logs into Gibbon as `msoe_admin`
2. opens the **MSOE Dashboard** module and waits for the SPA shell
3. runs a compliance scan
4. approves a parent notification whose recipient exists in Gibbon
5. verifies the outbox row, the `gibbonMessenger` draft, its target and receipt
   rows, the MailHog delivery, and both audit entries

Screenshots: `dashboard.png`, `compliance.png`, `approvals.png`, `audit.png`.

`e2e-result.json` is the machine-readable result. The captured run used action
`ACT-00705` (outbox row 66), created `gibbonMessenger` row 30 with one target
and one receipt, delivered MailHog message
`<179352306148.1.16448305567959743408@msoe.localhost>`, and recorded audit
entries 240 (`approval_decision/APPROVED`) and 241
(`side_effect/EXECUTED`).

## Dashboard probe

`probe.log` records `probe_dashboard.py`: Gibbon login, the SSO assertion on
the `/alchemist/app/` iframe, assertion exchange, an HttpOnly admin session,
`/me`, `/sis/status`, the React shell and its bundled asset, the CSP
`frame-ancestors` allow-list, and the absence of `X-Frame-Options` and API
keys in the HTML.

## Counts

`counts.json` is a point-in-time snapshot of the PostgreSQL, Gibbon, and
MailHog row counts taken immediately after the browser run. It is evidence of
a live stack, not a fixture that later tests assert against.

## Operator runbook

See `docs/first-run.md` for prerequisites, the one-command setup, the
reviewer click-through, and troubleshooting. The dashboard module source is
installed by `scripts/gibbon/bootstrap.sh` from `scripts/gibbon/module/`; that
source is the SSO version, not the older status-page iframe.

## M4 — Agent run on the synthetic stage (2026-11-09)

Reproduce with:

```bash
make demo-fast      # synthetic host, offline, no Gibbon containers
make e2e-agent      # Agent beat only (no PHP/MySQL/Apache in the path)
```

`playwright-agent.log` records the historical M7 green run of
`web/e2e/agent-demo.spec.ts`. That spec and the old Agent tab were removed in
the v3 command-center cleanup; the current gate is
`web/e2e/agent-home.spec.ts`. The old run demonstrated:

1. signs into the SPA at `/app/` with the demo service key
2. runs the attendance goal and asserts the measured request is **< 300 ms**
   with `100% offline (MSOE_LLM_EXTERNAL=off)`
3. runs the ungrounded carbon-footprint goal and asserts the visible
   `REFUSED / NO_EVIDENCE` banner
4. follows the invariant gate's approval link to
   `/approvals#ACT-…`, approves it, and verifies
   `approval_decision/APPROVED` + `side_effect/EXECUTED` in `audit_log`

Screenshots: `agent.png` (hero trace + refusal banner + invariant gate) and
`agent-approval.png` (approval inbox after the decision).
`agent-result.json` is the machine-readable result for the captured run:
`e0f13308d7ee4c8081caffc5` → `AWAITING_HUMAN`, measured `285.8 ms`,
approval `ACT-08137`, audit entries `3447`/`3448`.

The portal half of the invariant gate (`DOM Readback: 6/6 fields`,
`save_clicked: FALSE`, approval `ACT-07382`) comes from the real runtime trace
`7fceb01b6d654ce1baafc070`; the deterministic planner does not yet select
`portal.sink` (M7 split-screen work), so that trace was captured with a
scripted planner through the same runtime/tool/approval path.

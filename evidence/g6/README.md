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

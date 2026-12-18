# Secure SDLC and vulnerability management checklist

Status: internal checklist; independent audit is external gate E4.

## Pre-commit / change checklist

- [ ] One logical change per commit; `git diff --check` clean.
- [ ] No `.env*`, secrets, tokens, real student/parent/staff PII or MCP headers.
- [ ] Approval/outbox/audit path preserved; no direct send or write tools.
- [ ] Tenant isolation and RLS/tenant predicates exercised by tests.
- [ ] PII scrub, curfew, consent and small-cell suppression preserved.
- [ ] Offline mode `MSOE_LLM_EXTERNAL=off` still passes.
- [ ] Additive idempotent DDL only; no DROP/destructive rewrite.
- [ ] New dependency/config key only with explicit owner approval + ADR.
- [ ] Tests: narrow -> module -> `python3 -m pytest evals -q` normal + offline;
      `cd web && npx tsc --noEmit && npm test -- --run && npm run build`;
      Playwright smoke when review stack available.
- [ ] `python3 -m app.security_scan --requirements requirements.txt` clean.
- [ ] `python3 -m app.security_scan --requirements requirements.txt --sbom`?
      (SBOM is emitted by `run_security_scan`; record hash/package list in evidence).

## Vulnerability management

- Severity: P0 critical (active exploit/data loss), P1 high, P2 medium, P3 low.
- Record findings with owner and target date in `SecurityProgramme`.
- P0/P1: block release unless owner accepts risk in writing with expiry.
- Rotate any exposed credential immediately out-of-band and audit access.
- Re-scan after remediation; never weaken a test or guardrail to pass.
- Dependency patching goes through owner approval/ADR; never bump versions to
  hide a failure.

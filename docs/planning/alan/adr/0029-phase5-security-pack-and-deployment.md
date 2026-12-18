# ADR 0029 — Security pack and deployment topology (P5.27–P5.28)

- **Status:** Accepted (2026-12-18)
- **Context:** P5.27–P5.28 require executable security/compliance documentation
  and additive deployment artifacts without claiming certification or
  provisioning a cloud account.
- **Decision:**
  - `docs/security/` contains DPIA, DPA, subprocessor, threat-model, runbook,
    secure-SDLC, ISO/SOC 2 readiness and pen-test scope templates. Every
    document states `not_certified` or pending external gates.
  - `app/security_scan.py` refines `SECRET_ASSIGNMENT` to ignore Python
    identifiers/function calls while retaining scanner coverage for actual
    secret literals; the repository scan passes with zero findings.
  - `Dockerfile`, `web/Dockerfile`, `web/nginx.conf`, `infra/compose/compose.yaml`,
    `infra/compose/env.template`, `infra/scripts/*.sh` and `infra/README.md`
    define dev/staging/private-cloud/on-prem profiles, healthchecks, non-root
    containers, env-name-only secrets, migration/worker/backup/restore commands
    and blue/green rollback notes.
- **Consequences:** Managed cloud/KMS/SIEM provisioning (E9), independent audit
  (E4) and legal sign-off (E1) remain external gates. Compose config and script
  syntax are validated; image build/start requires package network or cache.

# Security & compliance execution pack (Phase 5 P5.27)

Status: **not_certified**. This pack is engineering preparation for external
gates E1/E4/E9. Nothing here is legal advice, an executed DPA/DPIA, or an
independent audit/certification. Certifications (ISO 27001, SOC 2), a
pen-test sign-off, DPIA/DPA execution and UAE counsel review remain external
owner gates.

## Pack index

| Area | Document |
|---|---|
| DPIA template and data map | [`DPIA.md`](DPIA.md) |
| DPA template | [`DPA.md`](DPA.md) |
| Subprocessor register | [`subprocessors.md`](subprocessors.md) |
| Threat model and red-team scope | [`threat-model.md`](threat-model.md) |
| Incident, breach, DR, retention, vuln runbooks | [`runbooks.md`](runbooks.md) |
| Secure SDLC and vulnerability management | [`secure-sdlc.md`](secure-sdlc.md) |
| ISO 27001 / SOC 2 readiness map | [`iso-soc2-readiness.md`](iso-soc2-readiness.md) |
| Pen-test scope and evidence pack | [`pen-test-scope.md`](pen-test-scope.md) |

## Executable evidence links

- Secret + SBOM scan: `python3 -m app.security_scan --requirements requirements.txt`
  (`app/security_scan.py`; offline, values never printed).
- Security headers, CSRF, upload validation, encryption: `app/security.py`,
  `app/middleware.py`; tests in `evals/phase5/test_p5_8_security.py`.
- Encrypted backup/restore drill CLI: `python3 -m app.backup export|restore`
  (`app/backup.py`; synthetic local KMS, production HSM is an external gate).
- Migrations/health checks: `python3 -m app.migrate` (`app/migrate.py`),
  `GET /health`; additive idempotent SQL under `data/migrations/`.
- Retention, compliance pack and DR drills: `app/routes_enterprise.py`
  (`/api/enterprise/v1/admin/compliance-pack`, `/admin/retention`,
  `/admin/drills`), `alan_platform/compliance.py`.
- Audit hash chain and outbox: `gate/audit.py`, `gate/outbox.py`,
  `app/repositories.py`.
- Release gate: see `PHASE-5-COMPLETION-PLAN.md` §9 and
  `evidence/phase-5.md`.

## Honest limitations

- No real school data, DPIA approval, DPA signature, external pen test,
  certification, HSM/KMS provisioning, SIEM integration or cloud account exists.
- Local backup encryption uses `SyntheticKms` for drills only.
- Native Arabic content review and live regulator/policy permissions remain
  external gates E6/E10.

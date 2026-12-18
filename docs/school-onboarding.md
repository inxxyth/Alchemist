# School onboarding and security pack

This page is the school-facing overview. It is a template/engineering pack, not
a legal agreement and not certification. External gates E1/E3/E4/E6/E9/E10
remain owner/external work.

## Onboarding steps

1. **Commercial and legal:** sign the DPA, complete the DPIA with the school
   DPO/guardian representative, confirm entity/contracting capacity and data
   residency (E1). Templates: `docs/security/DPA.md`, `docs/security/DPIA.md`.
2. **Identity and provisioning:** choose host launch / SSO (OIDC/SAML) adapter,
   provision the school/group tenant and roles, configure SCIM if used. Live
   SSO credentials are E3.
3. **Data mapping:** confirm canonical roster/CSDM sources, retention policy
   and consent/curfew/PII settings. Real student data requires the signed
   adult/entity/DPA gate (E1/E2).
4. **Connectors and channels:** enable certified connector adapters/channels
   only after vendor sandbox credentials are approved (E3); demonstrate with
   fakes and disabled flags first.
5. **Validation:** run the release gate (synthetic seed, API/DB/worker tests,
   Playwright critical paths, backup/restore drill, security scan, offline
   suite). Record evidence and obtain school sign-off.
6. **Pilot:** start in shadow mode, review the promotion scorecard, then move
   approval-gated workflows to L3 with named human approvers.

## Security and privacy summary

- **No unapproved write:** every external mutation is staged
  `PENDING_HUMAN_APPROVAL` and executed only through the signed outbox.
- **Tenant isolation:** session/assertion-derived `group_id`/`school_id`,
  PostgreSQL RLS on all tenant tables, cross-tenant denial tests.
- **PII discipline:** synthetic data only in this repository; outbound text is
  PII-scrubbed; logs redact secrets/PII; curfew/consent enforced.
- **Encryption and keys:** local synthetic KMS for drills; production BYOK/KMS/
  HSM is E9; secrets are never committed.
- **Residency and subprocessors:** GCC residency profiles and `not-provisioned`
  status until E5/E10; subprocessor list in `docs/security/subprocessors.md`.
- **Incidents and continuity:** runbooks, encrypted backup/restore and RPO/RTO
  drills in `docs/security/runbooks.md` and `app/backup.py`.
- **Assurance status:** **not_certified**; see `docs/security/README.md`,
  `docs/security/threat-model.md`, `docs/security/iso-soc2-readiness.md`,
  `docs/security/pen-test-scope.md`.

## Data subject and school requests

Erasure/forget requests are staged in the Gate with dual approval and produce
deletion receipts; retention changes are Gate-staged. Operators run backup/
restore drills and retain audit logs per the approved retention policy. The
school's DPO remains the first contact for data-subject requests until a signed
DPA names the controller/processor roles.

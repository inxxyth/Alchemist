# ISO 27001 / SOC 2 readiness map

Status: **not_certified** — readiness mapping only. Independent assessment,
pen test and certification decision are external gate E4. Do not represent
this product as ISO 27001 or SOC 2 certified.

| Control area | Current engineering evidence | Gap / owner gate |
|---|---|---|
| Access control / least privilege | RBAC/policy matrix, tenant RLS, session/CSRF/Origin tests (`test_p5_2`, `test_p5_3`, `test_p5_8`) | Real IdP/SSO and access recertification in pilot (E3) |
| Cryptography / key management | Envelope/KMS contract, D4 helper, encrypted backup drill (`app/security.py`, `app/backup.py`) | Production KMS/HSM and key ceremony (E9) |
| Logging & monitoring | Redacted JSON logs, audit hash chain, SIEM NDJSON, metrics/SLA (`test_p5_7`) | Live SIEM/on-call account (E9) |
| Change management | Repo commits, ADRs, review/QA gates, evidence files | Independent audit trail/sign-off (E4) |
| Incident response | `docs/security/runbooks.md` + breach runbook | Legal notification timelines/counsel (E1) |
| Business continuity / DR | Backup/restore drill and DR exercise records (`test_p5_7`, `/admin/drills`) | Real RPO/RTO drill on provisioned stack (E4/E9) |
| Vendor/subprocessor management | Register + DPA template (`subprocessors.md`, `DPA.md`) | Contracts/signatures (E1) |
| Privacy / DPIA | DPIA template + data map, PII scrub, retention/erasure tests | Executed DPIA/counsel (E1) |
| Secure development | Secure SDLC checklist, secret/SBOM scan, red-team tests | Independent code/pen review (E4) |
| Availability / performance | Load/scale target contracts (`alan_platform/resilience.py`) | Production load test on sized infrastructure (E4/E9) |
| Physical/environmental | Deployment contracts only | Cloud/on-prem provider attestations (E9) |

Certification status returned by `/admin/compliance-pack` and `app.routes_enterprise`
is `not_certified` until external audit completes.

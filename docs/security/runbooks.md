# Security, incident, breach, DR and retention runbooks

Status: executable engineering runbooks; notification timelines and authorities
must be confirmed by UAE counsel (E1). No live pager/SIEM/cloud account exists.

## 1. Incident response

1. Triage and contain: disable affected tenant feature flags/kill switch via
   Gate-staged admin change (`POST /api/enterprise/v1/admin/kill-switch`); never
   bypass dual control.
2. Preserve evidence: export redacted audit chain (`/api/enterprise/v1/admin/audit`)
   and SIEM NDJSON (`app/siem.py`); do not copy raw PII into tickets/logs.
3. Assess scope using request IDs/audit chain; rotate affected env-name
   credentials out-of-band (never commit secrets).
4. Eradicate/recover; validate with `python3 -m pytest evals -q` and web gate.
5. Post-incident review within 5 working days; track remediation findings in
   `SecurityProgramme` (`/api/enterprise/v1/admin/compliance-pack`).

## 2. Breach notification runbook

1. Confirm whether personal data was accessed/disclosed/lost; classify D1–D4.
2. Escalate to DPO/controller immediately; preserve evidence.
3. Controller/legal determines regulator and data-subject notifications under
   UAE PDPL and school policy; document decision and timeline in the breach log.
4. Do not notify data subjects directly from Alan; no automated external send.
5. Close with remediation evidence and update DPIA/threat model.

## 3. Backup and restore drill

Commands:

```bash
# export one tenant (synthetic drill; requires MSOE_DATABASE_URL + MSOE_SESSION_SECRET)
python3 -m app.backup export --group-id syn-group-001 --school-id syn-school-alpha \
  --out /tmp/opencode/tenant-backup.json
# restore into the same tenant-scoped database and verify manifest counts/hashes
python3 -m app.backup restore --group-id syn-group-001 --school-id syn-school-alpha \
  --in /tmp/opencode/tenant-backup.json
```

The CLI uses `SyntheticKms` for local drills only; production HSM/BYOK
provisioning is external gate E9. Tampered archives fail integrity verification
(`evals/phase5/test_p5_7_observability.py`). The backup table set covers
first-slice tables; P5.22 migration `0006` memory/graph tables are additive and
must be included in the next backup scope update before real pilots.

## 4. Retention and deletion

- Retention policy changes are staged via Gate (`POST /admin/retention-policy`)
  and require two distinct approvers; nothing applies directly.
- Erasure requests use `/memory/forget` (dual approval, `deleted=false` until
  executed) and return a receipt; memory `erase_subject` covers entries, graph
  nodes/edges and receipts (P5.22).
- No student facts are memorised; student erasure follows the school records
  process, never memory.

## 5. Vulnerability management

- Run `python3 -m app.security_scan --requirements requirements.txt` offline
  before release; secret findings block release, SBOM is recorded in evidence.
- Track findings in the security register (`SecurityProgramme`) with severity,
  owner, remediation and expiry; P0/P1 require closure or documented owner risk
  acceptance before a release commit.
- Dependency changes require owner approval and ADR update.

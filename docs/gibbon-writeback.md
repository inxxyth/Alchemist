# Gibbon write-back (Phase G4)

Approved actions now mutate Gibbon through `integrations/gibbon/write.py`.
Nothing is written before a human approval resolves the action.

## Operations

| Approval action | Gibbon tables | Result |
|---|---|---|
| `CREATE_LEAVE_REQUEST` | `gibbonStaffAbsence`, `gibbonStaffAbsenceDate` | Absence `Approved`, `coverageRequired='Y'`, one dated row |
| `ASSIGN_SUBSTITUTE` | `gibbonStaffCoverage`, `gibbonStaffCoverageDate` | `requestType='Assigned'`, `Requested`, substitute in `gibbonPersonIDCoverage` |
| `SEND_PARENT_NOTIFICATION` | `gibbonMessenger`, `gibbonMessengerTarget`, `gibbonMessengerReceipt` | `status='Draft'`, `email='Y'`, receipt `sent='N'`; never sent from Gibbon |
| `SEND_PARENT_NOTIFICATION` (delivery) | MailHog SMTP + API | Message id recorded in the outbox result |
| `SEND_FAMILY_DIGEST` | `gibbonMessenger`, `gibbonMessengerTarget`, `gibbonMessengerReceipt` | One sibling-consolidated digest; same draft-never-sent path as a parent notification. Source `family_notifications` rows flip to `dispatched` only after the write succeeds |

`UPDATE_SCHEDULE` remains a logged simulation; it has no Gibbon target.

## Least-privilege database account

`scripts/gibbon/writeback-grants.sql` creates `msoe_write@%` with
`SELECT, INSERT, UPDATE` on exactly the seven target tables — no `DELETE`, no
DDL and no access to other Gibbon tables. Apply it with:

```bash
bash scripts/gibbon/apply-writeback-grants.sh
```

Reads (school year, person, family, absence type) still use the existing
read-only `gibbon` account.

## Outbox and idempotency

`action_outbox` (PostgreSQL) has one row per approval action; `idempotency_key`
is unique. Each adapter write also carries a `[msoe:ACT-XXXXX]` marker, so a
retry after a lost response returns the existing row instead of duplicating it.

- repeated approval of an executed action returns the stored result with
  `"idempotent": true`
- a failed write leaves `status='FAILED'`, `last_error` and an attempt count
- `GET /api/v1/outbox?status=FAILED` lists failures
- `POST /api/v1/outbox/{id}/retry` retries explicitly (requires `approvals`)

A failed write is still audited as `EVENT_SIDE_EFFECT` with outcome `FAILED`;
the approval itself is audited `APPROVED`, so the two facts stay distinct.

## MailHog

`docker-compose.yml` runs `mailhog/mailhog:v1.0.1`:

- SMTP `mailhog:1025` (host `127.0.0.1:1025`)
- UI/API <http://127.0.0.1:8025>

`send_notification` delivers the approved letter to the sink and records the
`Message-ID`; the Gibbon messenger row remains a Draft.

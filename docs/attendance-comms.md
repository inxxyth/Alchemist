# Attendance outreach (WhatsApp / email)

Attendance management is a **three-click approval loop**:

```
Scan → Stage for approval → Approve batch
```

The scanner reads `attendance_logs`, applies the UAE attendance ladder in
`attendance_policy.py`, renders a deterministic English/Arabic notice and
stores it as a `PENDING_HUMAN_APPROVAL` row. Nothing is sent during scan or
staging. The only send path is the existing approval executor, which writes
through a replay-safe outbox row.

Open `/app/attendance` in the SPA.

---

## 1. What the scan counts

- Only `attendance_logs.status = 'absent'` inside the requested window
  (`excused` is excluded from escalation).
- A separate **lateness** scan looks at `status = 'late'`. A student with
  `MSOE_ATTENDANCE_LATE_THRESHOLD` (default 3) or more late arrivals gets a
  supportive `LATE_PATTERN_NOTICE`; lateness is never part of the Day 1–15
  punitive ladder.
- Effective days use `attendance_policy.compute_effective_absence_days`:
  a Friday, or the school day immediately before/after a declared public
  holiday, counts as **2.0**.
- Public holidays come from the request (`public_holidays`), otherwise the
  school's `school_calendar` rows, otherwise `MSOE_PUBLIC_HOLIDAYS`
  (comma-separated ISO dates as a fallback).
- `sen_profiles.attendance_exempt = TRUE` routes the student to
  `STAGE_SEN_SUPPORT_REVIEW`; the copy is supportive and never threatens
  expulsion, retention or transcripts.
- A student with no contact for the chosen channel is shown as
  `RECIPIENT_MISSING` and is never staged.

## 2. Escalation ladder

| Stage | Trigger (effective days) | Copy |
| --- | --- | --- |
| `DAY_1_NOTICE` | ≥ 1 | Confirm the absence / submit an excuse |
| `DAY_3_FIRST_WARNING` | ≥ 3 | First written warning; contact attendance officer |
| `DAY_6_SECOND_WARNING_COUNSELOR` | ≥ 6 | Second warning; counsellor and support plan |
| `DAY_10_FINAL_WARNING_GUARDIAN_PLEDGE` | ≥ 10 | Final warning; guardian pledge meeting |
| `DAY_15_REGULATOR_REFERRAL_ESIS` | ≥ 15 | Regulator referral through eSIS |
| `STAGE_SEN_SUPPORT_REVIEW` | SEN exempt | Support review, no punitive action |
| `LATE_PATTERN_NOTICE` | ≥ 3 late arrivals (configurable) | Supportive lateness-pattern notice |

Escalation is **monotonic**: a lower stage is skipped after a higher stage has
been staged or sent. Re-sending the same stage for the same absence dates is a
duplicate. A new absence date at the same stage is allowed after the cooldown
(`MSOE_ATTENDANCE_OUTREACH_COOLDOWN_HOURS`, default 72h).

## 3. API

### `GET /api/v1/attendance/issues`

Read-only scan. Query parameters:

```
since, until, grade_level, min_stage, channel, language,
include_sen_support, include_lateness, late_threshold, limit
```

Each issue includes `issue_type` (`ABSENCE` or `LATENESS`), the stage,
effective days, raw days, late count, double-counted dates, recipient
presence and an `outreach_status`:

```
ELIGIBLE · DUPLICATE · COOLDOWN · STAGE_REGRESSION · RECIPIENT_MISSING
```

### `POST /api/v1/attendance/stage-outreach`

```json
{
  "student_ids": [42, 57],
  "since": "2026-08-15",
  "until": "2026-11-12",
  "min_stage": "DAY_1_NOTICE",
  "channel": "email",
  "language": "en",
  "dry_run": false,
  "force": false,
  "include_lateness": true,
  "late_threshold": 3,
  "consolidate_family": true,
  "public_holidays": ["2026-09-08"]
}
```

- `student_ids` omitted → all eligible students in the cohort.
- `dry_run: true` or `MSOE_ATTENDANCE_OUTREACH_ENABLED=0` → rendered previews
  only; no approval or ledger rows.
- `channel: "email" | "whatsapp"`.
- `language` omitted → `students.preferred_language`, then `en`.
- `consolidate_family: true` folds siblings in the same family, same stage,
  same channel/language and same recipient into **one** approval with a
  family notice. The ledger still records one row per student so each child's
  escalation history remains auditable; approving the family notice marks all
  of them `SENT` together.
- The response is a batch result with `batch_id`, per-status counts and each
  staged `approval_id`.

### `GET /api/v1/attendance/outreach`

Read the ledger, joined to the approval status. Filters: `status`,
`student_id`, `batch_id`, `limit`.

### `GET /api/v1/attendance/calendar` / `POST /api/v1/attendance/calendar`

Manage the school holiday calendar used for Friday/holiday double-counting.
`POST` accepts `action: "ADD" | "REMOVE"`, `dates`, `kind`
(`PUBLIC_HOLIDAY` by default) and an optional `label`. Calendar changes are
reference-data writes and are audited; they are not parent messages.

### `POST /api/v1/comms/whatsapp/status`

A signed delivery receipt from the WhatsApp provider:

```json
{
  "school_id": "default",
  "message_id": "wamid.HBgM...",
  "status": "delivered",
  "timestamp": "1763000000"
}
```

The endpoint uses the same `X-Hub-Signature-256` secret as the inbound
webhook. Receipts are monotonic: `SENT → DELIVERED → READ`; a late
`delivered` receipt never downgrades a `READ` row.

### `GET /api/v1/approvals/pending?outreach_kind=ATTENDANCE_ESCALATION&batch_id=...`

The existing approval inbox, filtered to one attendance batch.

### `POST /api/v1/approvals/execute-batch`

```json
{
  "batch_id": "ATTB-20261112-0001",
  "decision": "approve",
  "reviewer": "principal",
  "note": "Morning attendance run"
}
```

Calls the normal `execute_approval` path per item, including preflight, the
curfew check, the outbox and the audit rows. The batch is scoped to the
caller's school and capped at 100 actions.

## 4. Preflight

An attendance notice is blocked at approval time when:

- the recipient is missing;
- the body is empty;
- the absence evidence is empty;
- the evidence now resolves to a **different** stage (for example an absence
  was corrected to `excused`) — rescan before sending;
- a lateness notice no longer meets the late-arrival threshold;
- the ledger row is already `SENT`;
- the channel is not configured;
- the routine message is inside the 20:00–07:00 GST curfew.

`force` can override blockers except the clinic's hard safety gates; it is
recorded in the audit row.

## 5. Transport

- **Email** goes through the configured host adapter (`write_message`).
- **WhatsApp** goes through `messaging.deliver_whatsapp` (Meta Cloud API) and
  refuses with `CHANNEL_NOT_CONFIGURED` unless `MSOE_WHATSAPP_TOKEN` and
  `MSOE_WHATSAPP_PHONE_NUMBER_ID` are set.

Production note: Meta requires a pre-approved message template (or an open
24-hour customer-service window) for business-initiated messages. Attendance
payloads carry a `provider_template` object with `name`, `language` and
positional `variables`; `messaging.deliver_whatsapp` sends the template in
`auto`/`template` mode and falls back to plain text only when no template is
staged. Set `MSOE_WHATSAPP_TEMPLATE_MODE=template` to require templates for
every outbound WhatsApp message.

## 6. Environment

```bash
MSOE_ATTENDANCE_OUTREACH_ENABLED=1          # 0 = dry-run only
MSOE_ATTENDANCE_WINDOW_DAYS=90
MSOE_ATTENDANCE_OUTREACH_COOLDOWN_HOURS=72
MSOE_ATTENDANCE_MAX_PER_BATCH=200
MSOE_ATTENDANCE_LATE_THRESHOLD=3
MSOE_PUBLIC_HOLIDAYS=2026-09-08,2026-12-02   # fallback if school_calendar is empty
MSOE_WHATSAPP_TOKEN=
MSOE_WHATSAPP_PHONE_NUMBER_ID=
MSOE_WHATSAPP_API_VERSION=v21.0
MSOE_WHATSAPP_TEMPLATE_MODE=auto             # auto | text | template
MSOE_WHATSAPP_WEBHOOK_SECRET=                # also verifies delivery receipts
```

## 7. Ledger

`attendance_outreach` is the duplicate and audit ledger:

```
STAGED → SENT → DELIVERED → READ
   ├── REJECTED
   └── FAILED → (retry) → SENT
```

`provider_message_id` links the row to the WhatsApp receipt. Receipts are
applied monotonically; a `delivered` receipt cannot downgrade a `READ` row.
A consolidated family notice shares one provider message id across the
sibling ledger rows, so one receipt updates all of them.

`outreach_key = sha256(school | student | stage | sorted(absence_dates) |
channel | language)`. A `STAGED` or `SENT` row with the same key blocks a
duplicate. A `FAILED` or `REJECTED` row can be re-claimed on the next scan.

## 8. Tests

```bash
python -m pytest test_attendance_comms.py test_attendance_api.py -q
cd web && npm test && npm run build
```

`test_attendance_comms.py` is database-free (scanner, renderer, preflight,
dedup). `test_attendance_api.py` runs the real PostgreSQL path: scan → stage →
preflight → batch approve → ledger.

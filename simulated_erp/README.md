# Simulated School ERP/SIS (synthetic battle-test environment)

A local, deterministic, **synthetic** custom school ERP/SIS server used to
battle-test Alan/Valora with realistic school structure and data without any
real student, parent, staff or school PII.

## What it simulates

One multi-school group (`syn-group-001`) with two schools:

- **Alpha:** `Al Waha International School (Synthetic Alpha)` — KG1–Grade 12,
  two sections per grade, ~516 students in the `standard` profile.
- **Beta:** `Al Waha Primary School (Synthetic Beta)` — KG1–Grade 6, two
  sections per grade, ~216 students in the `standard` profile.

Generated modules (all deterministic from `--seed`, default `20261216`):

- schools, academic terms, school calendar/holidays
- staff (leadership, teachers, attendance, registrar, counselling, clinic,
  inclusion, finance, IT, DPO, safeguarding, HR, library)
- sections/classes, students, guardians, families (with siblings), enrollments
- timetable (7 periods × Monday–Friday per section)
- attendance sessions and per-student events (`P/A/L/E`, late minutes,
  unmarked session edge case, absent/late/excused patterns for escalation tests)
- assessments (including one unpublished draft) and grades (including missing
  scores)
- clinic visits (including a flu-like cluster), consents (granted/expired/
  withdrawn/missing), fee invoices (`paid/partial/pending/overdue`)
- documents metadata (synthetic excerpts/checksums) and staff absences/cover
- incremental changes feed (`/api/v1/changes`) and request audit log

All emails use `@example.invalid`; phones are synthetic `+9715...` placeholders;
names are generated realistic combinations, not real people. Every record is
marked synthetic/creation-time deterministic.

### Profiles

- `compact`: 22 students / 4 sections — fast tests and smoke runs.
- `standard` (default for `serve`): ~732 students / 44 sections / ~27.8k
  attendance events / ~5.9k grades — realistic scale for battle testing.

## Run the server

```bash
# Start on http://127.0.0.1:8100 with standard profile
python3 -m simulated_erp serve --host 127.0.0.1 --port 8100 --profile standard

# Or compact for quick smoke
python3 -m simulated_erp serve --port 8100 --profile compact

# Print dataset stats without starting a server
python3 -m simulated_erp stats --profile standard

# Export a deterministic JSON snapshot
python3 -m simulated_erp generate --profile standard --out /tmp/opencode/erp-standard.json
```

The server is intentionally **read-only**: `POST/PUT/PATCH/DELETE` return `405
READ_ONLY_SIMULATION` and are logged in the request audit. This verifies Alan
never attempts an unapproved write through a connector.

## Auth and tenant scoping

Use a bearer token or `X-API-Key` header. The local defaults are synthetic
development keys (override via `MSOE_SIM_ERP_KEY_ALPHA`,
`MSOE_SIM_ERP_KEY_BETA`, `MSOE_SIM_ERP_KEY_GROUP`):

| Key | Scope |
|---|---|
| `sim-erp-alpha-read` | `syn-school-alpha` only |
| `sim-erp-beta-read` | `syn-school-beta` only |
| `sim-erp-group-read` | both schools + `/__sim/requests` audit view |

```bash
curl -s -H 'Authorization: Bearer sim-erp-group-read' \
  http://127.0.0.1:8100/api/v1/meta | python3 -m json.tool
curl -s -H 'Authorization: Bearer sim-erp-alpha-read' \
  'http://127.0.0.1:8100/api/v1/students?limit=5'
```

- Missing/invalid key → `401` with `{"error": {"code", "message"}}`.
- Requesting another school's `school_id` or detail record → `403`/`404`.
- `/health` is public for liveness checks.

## Endpoints

All list endpoints support cursor pagination (`limit` 1–200 default 50,
`cursor` opaque `next_cursor`), `school_id`, `updated_since` (alias `since`),
date range `from`/`to`, common exact filters (`section_id`, `student_id`,
`family_id`, `guardian_id`, `grade`, `subject`, `staff_id`, `code`, `day`,
`status`, `channel`, `role`, `active`, `published`, `search`), and return:

```json
{"items": [], "count": 0, "total": 0, "limit": 50, "next_cursor": null}
```

| Endpoint | Contents |
|---|---|
| `GET /health` | public liveness, schema/profile/hash |
| `GET /api/v1/meta` | accessible schools, canonical counts, `roster_counts`, terms, capabilities |
| `GET /api/v1/schools` | school records |
| `GET /api/v1/terms` | academic terms |
| `GET /api/v1/calendar` | school days and holidays |
| `GET /api/v1/staff` | staff records (`role` filter) |
| `GET /api/v1/sections` / `GET /api/v1/classes` | sections/classes (ManageBac-compatible alias) |
| `GET /api/v1/students`, `GET /api/v1/students/{id}` | students (iSAMS-compatible path) |
| `GET /api/v1/guardians`, `/families`, `/enrollments` | family/roster links |
| `GET /api/v1/timetable` | timetable slots (iSAMS-compatible path) |
| `GET /api/v1/attendance`, `/attendance/events`, `/attendance/sessions` | attendance events/sessions (iSAMS-compatible events path) |
| `GET /api/v1/assessments`, `/grades` | assessments/grades (`include_unpublished=true` for drafts) |
| `GET /api/v1/clinic/visits` | clinic visits |
| `GET /api/v1/consents` | channel consent ledger |
| `GET /api/v1/finance/invoices` | fee invoices |
| `GET /api/v1/documents` | synthetic document metadata |
| `GET /api/v1/staff-absences` | staff absence/cover rows |
| `GET /api/v1/changes?since=<cursor>` | incremental change feed |
| `GET /__sim/requests` | server request audit (requires `sim:admin` scope) |

Additional detail endpoints exist for `staff`, `sections`, `guardians`,
`families`, `assessments` and `documents`.

## Notes for the next battle-test step

- The dataset is ready to be connected to Alan through a connector/client. The
  existing Tier-1 certified-provider pattern in `connectors/certified/providers.py`
  uses paths like `/api/v1/students`, `/api/v1/attendance`, `/api/v1/timetable`
  with `items` + `next_cursor`; this server matches that shape.
- All contact addresses are `@example.invalid`; when we connect real Gmail and
  Outlook test accounts, we will map allowlisted test recipients separately
  rather than sending to dataset addresses.
- No real student/parent/staff data and no external network calls are used by
  the simulator.

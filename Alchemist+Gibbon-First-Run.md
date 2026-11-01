# Alchemist + Gibbon — First Run & Complete Integration Plan

**Status:** G5 DONE — G0–G5 complete; ready for G6–G7 implementation
**Date:** 2026-11-01
**Repo:** `/home/inxxyth/Desktop/Alchemist`
**Target:** make a mock **Gibbon v31** the host application for Alchemist's four services, with a real embedded graphical frontend and approved write-back into Gibbon.

> **Baseline status (2026-11-01):** Phase G0 is complete and verified via `bash .claude/validate.cmd` (5 running containers, Gibbon v31.0.00 submodule pinned at `65f86bf061fa6e5d6d748b00df51b134a5b32cc0`, `MSOE Dashboard` PHP module active, `gibbon_bridge.py` syncing 414 students / 47 staff / 360 attendance / 36 fees, `test_api.py` 9/9 green). Proceed to Phase G1.

---

## 1. Executive summary

Alchemist today is a **backend engine with a JSON API**. It can read a Gibbon MySQL database and compute four services, but it has **no product UI** and **no write-back** into Gibbon. The previous "MSOE Dashboard" was an iframe wrapper around `/docs` and `/health`; it was never the four services.

Gibbon itself is also **not currently runnable from this repo**:

- `gibbon/` is a dangling gitlink (`160000 commit 65f86bf…`) with **no `.gitmodules`** and no working tree.
- There is **no `gibbon_app` container and no `gibbon-app` image** on this host.
- The module files (`gibbon/modules/MSOE Dashboard/…`) referenced by `IMPLEMENTATION-LEDGER.md` are **not in the repo**.
- Only the MySQL data container, the SQL dumps, the bridge/bootstrap scripts, and the module DB installer survive.

So the first run is not "start the stack" — it is **restore Gibbon, prove the old path, then build the missing product layer**.

The plan below is ordered so every phase produces a verifiable demo:

1. **G0** restore and run Gibbon
2. **G1** fix the data contract (the current mappings hide risk)
3. **G2** build the real frontend
4. **G3** embed it in Gibbon with SSO
5. **G4** close the loop with approved write-back
6. **G5** make sync operational
7. **G6** prove it end-to-end
8. **G7** extract the reusable layer for other SIS

---

## 2. Verification: is Gibbon actually there?

### 2.1 What was checked (2026-10-25)

| Check | Command | Result |
|---|---|---|
| Working tree | `ls -la gibbon` | **Empty directory** |
| Git index | `git ls-tree HEAD gibbon` | `160000 commit 65f86bf061fa6e5d6d748b00df51b134a5b32cc0 gibbon` |
| Submodule config | `ls .gitmodules` | **Missing** |
| Object resolvable | `git cat-file -t <sha>` | `fatal: could not get object info` |
| Containers | `podman ps -a` | `msoe_postgres`, `msoe_neo4j`, `msoe_api`, `gibbon_db` — all **Exited**; **no `gibbon_app`** |
| Images | `podman images` | `msoe-api:latest` present; **no `gibbon-app:latest`** |
| Module files | `find gibbon` | **None** |
| SQL dumps | `gibbon.sql`, `gibbon_demo.sql` | Present; `gibbon.sql` = **208 tables**, `gibbon_demo.sql` = demo rows |
| Host tooling | `node`, `python3`, `php`, `composer` | Node 22.23.1, Python 3.14.8, **no PHP**, **no Composer** |

### 2.2 What the dangling gitlink means

The parent repo recorded `gibbon` as a **submodule commit** but never committed `.gitmodules`. The commit `65f86bf…` is a real upstream Gibbon commit (2026-10-16, `v31.0.00` line), but Git cannot clone it because there is no URL. The working tree is empty, so:

- the Gibbon PHP source is gone from this checkout,
- the custom `MSOE Dashboard` module is gone with it,
- the `gibbon_app` service cannot start.

### 2.3 Existing data containers — do not delete blindly

`gibbon_db` is running from an **anonymous volume** and was created with `MYSQL_ROOT_PASSWORD=msoe_root_2026`, while `docker-compose.yml` says `msoe_gibbon_root_2026` and declares a **named** volume `gibbon_db_data`. The named volume does not exist on this host.

`msoe_postgres` similarly has both `msoe_pgdata` and `msoe_msoe_pgdata` volumes present.

**Before any `compose down -v` or container recreation:**

```bash
# Preserve the existing Gibbon DB (anonymous volume)
podman exec gibbon_db mysqldump -uroot -pmsoe_root_2026 --databases gibbon \
  > /tmp/opencode/gibbon_live_$(date +%Y%m%d).sql

# Preserve the existing MSOE DB
podman exec msoe_postgres pg_dump -U msoe_admin -d msoe_db \
  > /tmp/opencode/msoe_live_$(date +%Y%m%d).sql
```

Then either keep the existing containers or restore the dumps into the compose-managed named volumes. **Never** run `down -v` before this.

### 2.4 Verdict

> **Gibbon is not present as software. Only its database dump and a dangling git pointer remain. G0 must restore it.**

---

## 3. Gibbon exploration (what we are integrating with)

### 3.1 Stack and shape

- **Gibbon v31.0.00**, PHP 8.3 + Apache, MySQL 8.0.
- 208 tables in `gibbon.sql`.
- Server-rendered PHP; **no core REST API** (it is on the roadmap, not shipped).
- Module system with DB-registered actions and permissions.
- Theme layer under `themes/Default`.

### 3.2 How a custom module works

A module is a directory:

```
gibbon/modules/<Module Name>/
    <entry>.php            # page rendered at index.php?q=/modules/<Module Name>/<entry>.php
    moduleFunctions.php    # optional helpers
    src/…                  # optional domain classes
```

A page typically:

```php
if (isActionAccessible($guid, $connection2, '/modules/MSOE Dashboard/msoeDashboard.php') == false) {
    $page->addError(__('You do not have access to this action.'));
} else {
    $page->breadcrumbs->add(__('MSOE Dashboard'));
    // $session, $container, $pdo, $page are available
}
```

Registration is three DB rows:

- `gibbonModule` — module name, `entryURL`, active
- `gibbonAction` — action name, URL list, menu visibility, default permissions
- `gibbonPermission` — role/action grant

`gibbon_install_msoe_module.py` already writes those rows. **It does not create the PHP files.** That is the missing half.

### 3.3 Auth and roles

Gibbon uses a server-side session. Relevant roles:

| `gibbonRoleIDPrimary` | Role |
|---|---|
| `001` | Administrator |
| `002` | Teacher |
| `003` | Student |
| `004` | Parent |
| `006` | Support Staff |

The module can read `$session->get('gibbonPersonID')`, `$session->get('username')`, `$session->get('gibbonRoleIDPrimary')`, and `$session->get('gibbonSchoolYearID')`.

### 3.4 Key tables for this integration

| Area | Tables | Notes |
|---|---|---|
| People | `gibbonPerson`, `gibbonRole` | Students = role `003`; staff = `002`; `status='Full'` = active |
| Enrolment | `gibbonStudentEnrolment`, `gibbonYearGroup`, `gibbonFormGroup` | Grade comes from `gibbonYearGroup.sequenceNumber` |
| Parents | `gibbonFamily`, `gibbonFamilyAdult`, `gibbonFamilyChild` | **The correct parent contact source** — not `gibbonPerson.email` |
| Attendance | `gibbonAttendanceLogPerson`, `gibbonAttendanceCode`, `gibbonAttendanceLogFormGroup` | Multiple logs per person/day; codes are `Present`, `Present - Late`, `Absent`, `Left`, … |
| Finance | `gibbonFinanceInvoice`, `gibbonFinanceInvoicee`, `gibbonFinanceInvoiceFee`, `gibbonFinanceBillingSchedule`, `gibbonFamilyChild` | Invoice is family-level; fees fan out to children |
| Staff | `gibbonStaff`, `gibbonDepartmentStaff`, `gibbonCourseClassPerson`, `gibbonCourse`, `gibbonCourseClass` | Real subjects/departments live here; current connector hardcodes "Mathematics" |
| Leave | `gibbonStaffAbsence`, `gibbonStaffAbsenceDate`, `gibbonStaffAbsenceType` | Natural write-back target for approved leave |
| Cover | `gibbonStaffCoverage`, `gibbonStaffCoverageDate` | Natural write-back target for substitute dispatch |
| Messenger | `gibbonMessenger`, `gibbonMessengerTarget`, `gibbonMessengerReceipt` | Draft/send parent letters; `status='Draft'` is the safe demo mode |
| Timetable | `gibbonTT`, `gibbonTTDay`, `gibbonTTColumnRow`, `gibbonTTDayRowClass` | Needed to know real periods/classes |
| Custom fields | `gibbonCustomField`, `*.fields` | Only route for data Gibbon core does not model (e.g. vaccination) |

### 3.5 Critical data fact: Gibbon has no vaccination field

`grep -i 'vaccin\|immuni' gibbon.sql` returns **nothing**. The current connector hardcodes:

```python
'up_to_date' AS vaccination_status,
```

and `sis_adapter._normalize_vaccination()` also defaults missing values to `up_to_date`. That means the compliance service can **never** raise a vaccination finding from Gibbon. This is a false-negative, not a feature. G1 must fix it.

---

## 4. Current integration map (what already exists)

```
Gibbon MySQL :3306
      │  direct SQL (pymysql)
      ▼
connectors/gibbon/connector.py
      │  canonical batch
      ▼
sis_adapter.ingest_batch()
      ├──▶ Postgres: students, attendance_logs, fee_ledgers, staff
      └──▶ Neo4j: Student / RiskFlag / policy paths

main.py (FastAPI :8000)
      ├── /api/v1/audit/compliance
      ├── /api/v1/curriculum/harmonize
      ├── /api/v1/operations/substitute-dispatch
      ├── /api/v1/executive/query
      ├── /api/v1/approvals/*
      ├── /api/v1/audit/log
      ├── /api/v1/roi/*
      └── /api/v1/sis/*

approval_store (Postgres)
      └── execute → _simulate_execution()  ← no Gibbon write
```

### What is genuinely working

- Direct MySQL read of Gibbon people/attendance/fees.
- Incremental watermarks + tombstones for people.
- Postgres upserts and Neo4j graph sync.
- Four services returning structured JSON.
- Durable approvals, audit log, ROI events.
- Policy-pack loading and validation.
- Module DB registration and a login probe (when the module exists).

### What is missing

- Gibbon source and app runtime.
- Any product UI.
- Browser-safe auth.
- Gibbon write-back.
- Correct parent/staff/attendance/vaccination mappings.
- Automatic sync loop.
- End-to-end proof.

---

## 5. Gap analysis

Priority: **P0** = blocks a first run; **P1** = blocks a credible demo; **P2** = production hardening.

### A. Runtime and source

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| A1 | Gibbon source missing | `gibbon/` empty; dangling gitlink; no `.gitmodules` | Cannot run Gibbon at all | P0 — pin upstream `v31.0.00` as a real submodule or bootstrap clone |
| A2 | No `gibbon-app` image/container | `podman images`, `podman ps -a` | `gibbon_app` service fails | P0 — build `gibbon_build/Dockerfile`; add compose `build:` or a Make target |
| A3 | No `config.php` / `vendor/` | Source absent | Gibbon cannot connect/start | P0 — bootstrap script writes config + runs `composer install` |
| A4 | Module PHP files missing | Ledger references files not in repo | Menu entry 404s | P0 — recreate `modules/MSOE Dashboard/` |
| A5 | No one-command first run | Manual Windows-oriented RUNBOOK | Fragile onboarding | P1 — `scripts/gibbon/bootstrap.sh` + `make first-run` |
| A6 | Existing DB volumes mismatch compose | `gibbon_db` anonymous volume; named volume absent; root password differs | Recreating containers can lose data | P0 — dump/restore before recreate |

### B. Product UI

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| B1 | No frontend application | Only `GET /` landing HTML, Swagger, static proof book | Nothing for a principal to use | P0 — build `web/` SPA |
| B2 | Dashboard is iframes to docs/health | `probe_dashboard.py`, ledger T5.4 | Not the four services | P0 — replace with real dashboard |
| B3 | No design system/theming | No CSS/JS app | Looks like a developer tool | P1 — tokens, layout, brand config |
| B4 | No student detail or evidence path UI | API returns `policy_citations` only | Cannot inspect a case | P0 — compliance detail + graph viewer |
| B5 | No approvals UI | Only JSON endpoints | Human-in-the-loop unusable | P0 — approvals inbox |
| B6 | No empty/error/loading/degraded states | Landing page only | Confusing failures | P1 — state components |
| B7 | No mobile/accessibility | None | School reality | P1 — responsive + WCAG pass |

### C. Identity and embedding

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| C1 | Browser cannot use `X-API-Key` | Middleware requires header on every `/api/v1/*` | SPA cannot authenticate safely | P0 — session auth |
| C2 | No SSO / launch token | None | No link between Gibbon user and Alchemist | P0 — HMAC-signed launch token |
| C3 | No role mapping | None | Every user sees everything | P0 — Gibbon role → Alchemist permission |
| C4 | No cookie/CSRF strategy | API-key only | Session security undefined | P0 — HttpOnly cookie + CSRF or bearer-in-memory |
| C5 | CORS `*`; no `frame-ancestors` | `main.py` CORS config | Iframe blocked or unsafe | P0 — explicit origins + CSP |
| C6 | Iframe token handling undefined | None | Token leakage risk | P1 — fragment exchange, short TTL |

### D. Write-back (the "seamless" gap)

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| D1 | Parent notification simulated | `_simulate_execution()` returns `simulated: True` | Nothing is sent | P0 — MailHog demo + Messenger draft |
| D2 | Schedule mutation simulated | `_simulate_execution()` | Timetable never changes | P0 — `gibbonStaffCoverage` write |
| D3 | Leave request writes to Alchemist PG only | `CREATE_LEAVE_REQUEST` inserts `leave_requests` | Gibbon unaware | P0 — write `gibbonStaffAbsence` |
| D4 | No Gibbon write adapter | None | No two-way integration | P0 — `integrations/gibbon/write.py` |
| D5 | No idempotency/outbox/retry | Approval can be retried only manually | Duplicate side effects | P0 — outbox + idempotency key |
| D6 | No Messenger draft integration | None | Parent letters stay in Alchemist | P1 — `gibbonMessenger` draft |
| D7 | No rollback/compensation | None | Partial writes | P1 — transaction + failure state |

### E. Data correctness (the hidden risk)

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| E1 | Vaccination hardcoded `up_to_date` | `connectors/gibbon/connector.py`; `_normalize_vaccination` | Compliance misses unvaccinated students | P0 — custom field/table; default `missing` |
| E2 | Parent contact uses student email | `fetch_students` uses `p.email`/`emailAlternate` | Letters go to the wrong address | P0 — join `gibbonFamilyAdult` |
| E3 | Staff subjects hardcoded "Mathematics" | `fetch_staff` | Substitute recommendations are fiction | P0 — join course/class/department |
| E4 | Multiple attendance logs per day overwrite | `UNIQUE (student_id, attendance_date)`; connector pulls all logs | Attendance rate wrong | P0 — aggregate per person/day |
| E5 | No leave/absence sync | `gibbonStaffAbsence` unused | Substitute service blind to real leave | P0 — sync absences |
| E6 | No timetable/class data | `staff.assigned` hardcoded 0 | Periods/coverage cannot be computed | P0 — map timetable/classes |
| E7 | Fee fan-out may duplicate | invoicee → family → children; no dedupe | Inflated/incorrect fee rows | P1 — dedupe by invoice+student |
| E8 | Curriculum hardcoded British | `_ORG_CURRICULUM` env default | Wrong curriculum for CBSE/IB | P1 — config/custom field |
| E9 | Person edits not detected | `gibbonPerson` has no updated-at | Stale names/contacts | P1 — status sweep + full resync schedule |
| E10 | No vaccination/medical source | Gibbon core has no field | Cannot honestly claim coverage | P1 — decide source with school |

### F. Sync and operations

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| F1 | Manual bridge only | `gibbon_bridge.py` CLI | Demo data goes stale | P1 — scheduled loop |
| F2 | No Gibbon event/webhook | None | No real-time updates | P2 — optional polling/webhook |
| F3 | No sync status UI | `schema_status()` JSON only | Operator cannot see health | P1 — status panel |
| F4 | No connector health in UI | `_connector_health_snapshot` exists | Hidden failures | P1 — surface it |
| F5 | No retry/backoff/dead-letter | None | Silent sync failures | P1 — outbox/worker |

### G. Verification and documentation

| ID | Gap | Evidence | Impact | Fix |
|---|---|---|---|---|
| G1 | No E2E test | `probe_dashboard.py` only checks iframes | Cannot prove integration | P0 — Playwright E2E |
| G2 | No frontend tests | None | UI regressions | P1 — Vitest/Playwright |
| G3 | No write-back tests | None | Dangerous | P0 — disposable MySQL schema |
| G4 | README effectively empty | UTF-16 `# Alchemist` | No onboarding | P1 — real README |
| G5 | Runbook is Windows-specific | `RUNBOOK.md` | Linux/podman first run fails | P1 — cross-platform runbook |
| G6 | No license/security docs | None | Commercial blocker | P2 — add before external sharing |

---

## 6. Target architecture (Gibbon-first)

```
┌──────────────────────────────────────────────────────────────────────┐
│ Gibbon v31  (PHP 8.3 / Apache / MySQL 8.0)          http://:8080     │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────────┐  │
│  │ MSOE Dashboard module (PHP)                                    │  │
│  │  • reads Gibbon session + role                                 │  │
│  │  • signs a short-lived launch token (HMAC)                     │  │
│  │  • renders the Alchemist SPA full-page                         │  │
│  └───────────────────────────────┬────────────────────────────────┘  │
│                                  │ iframe or /alchemist reverse proxy │
│  ┌───────────────────────────────▼────────────────────────────────┐  │
│  │ Alchemist SPA (React + Vite)                                   │  │
│  │  Dashboard · Compliance · Curriculum · Substitutes · Executive │  │
│  │  Approvals · Audit · ROI · Graph evidence                      │  │
│  └───────────────────────────────┬────────────────────────────────┘  │
└──────────────────────────────────┼───────────────────────────────────┘
                                   │ HTTPS / JSON
┌──────────────────────────────────▼───────────────────────────────────┐
│ Alchemist API (FastAPI :8000)                                        │
│  /auth/gibbon → session        /api/v1/* → four services             │
│  approvals · audit · roi · sis · graph                               │
│                                                                      │
│  Postgres: derived data, approvals, audit, outbox                    │
│  Neo4j: policy graph + risk paths                                    │
└──────────────────────────────┬───────────────────────────────────────┘
                               │ reads (SQL) / writes (adapter)
┌──────────────────────────────▼───────────────────────────────────────┐
│ Gibbon MySQL                                                         │
│  reads: person, family, enrolment, attendance, finance, staff, TT    │
│  writes: staffAbsence, staffCoverage, messenger (draft), audit note  │
└──────────────────────────────────────────────────────────────────────┘
```

### Design rules

1. **Gibbon remains the system of record.** Alchemist keeps a derived copy for the graph and audit; it never becomes the SIS.
2. **Reads may use SQL directly** (Gibbon has no API). **Writes must go through a Gibbon-side adapter** (PHP endpoint or a tightly scoped writer) so schema rules and audit live in one place.
3. **The SPA never holds an API key.** It exchanges a Gibbon-signed launch token for a short-lived session.
4. **Every side effect is staged, approved, idempotent, and audited.**
5. **No fake risk data.** If Gibbon does not have vaccination status, Alchemist reports `missing`/`unknown`, not `up_to_date`.

---

## 7. Implementation plan

### Phase G0 — Restore and prove Gibbon

**Goal:** a clean checkout can bring up Gibbon v31 and the old bridge.

| Task | Work | Files |
|---|---|---|
| G0.1 | Pin Gibbon source. Preferred: add `.gitmodules` + real submodule at `gibbon/` pinned to `65f86bf…` (v31.0.00). Alternative: `scripts/gibbon/bootstrap.sh` shallow-clones into `gibbon/` and records the SHA. | `.gitmodules`, `scripts/gibbon/bootstrap.sh` |
| G0.2 | Add a compose `build:` for `gibbon_app` (`gibbon_build/Dockerfile`) and `api` (root `Dockerfile`), or a `Makefile` that builds `gibbon-app:latest` and `msoe-api:latest` before `up`. | `docker-compose.yml`, `Makefile` |
| G0.3 | Write `gibbon/config.php` from env (`DB_HOST`, `DB_NAME`, `DB_USERNAME`, `DB_PASSWORD`, `ABSOLUTE_URL`). Do not commit it. | `scripts/gibbon/config.php.template` |
| G0.4 | Composer install in the Gibbon tree (inside the PHP container). | bootstrap script |
| G0.5 | Preserve existing DB volumes; then load `gibbon.sql` + `gibbon_demo.sql` into the compose-managed MySQL volume. | `scripts/gibbon/restore-db.sh` |
| G0.6 | Run `gibbon_bootstrap_settings.py` and `gibbon_install_msoe_module.py`. | existing scripts |
| G0.7 | Recreate the module files (minimum: `msoeDashboard.php` + `moduleFunctions.php`) and verify `probe_dashboard.py` 200s. | `gibbon/modules/MSOE Dashboard/` |
| G0.8 | Run `gibbon_bridge.py` and verify counts (students/staff/attendance/fees). | existing |

**Acceptance**

- `podman compose up -d` → five healthy containers.
- `http://127.0.0.1:8080` login works.
- `index.php?q=/modules/MSOE%20Dashboard/msoeDashboard.php` → HTTP 200, no access denied.
- `python probe_dashboard.py` passes.
- `python gibbon_bridge.py` returns non-zero counts and no errors.
- `GET /health` is healthy; `test_api.py` 9/9.

**Do not** delete `gibbon_db` or its anonymous volume before G0.5.

---

### Phase G1 — Fix the data contract

**Goal:** the data Alchemist reasons over is true to Gibbon.

| Task | Work | Files |
|---|---|---|
| G1.1 | Parent/guardian mapping: `gibbonFamilyChild` → `gibbonFamilyAdult` → `gibbonPerson`, ordered by `contactPriority`; use `contactEmail='Y'`; fallback to student email only when no adult exists. | `connectors/gibbon/connector.py` |
| G1.2 | Staff mapping: subjects from `gibbonCourseClassPerson` → `gibbonCourseClass` → `gibbonCourse`; department from `gibbonDepartmentStaff` → `gibbonDepartment`; role from `gibbonStaff.jobTitle`; `max_periods`/`assigned` from config or timetable. | connector + field maps |
| G1.3 | Attendance aggregation: one row per `(gibbonPersonID, date)`. Prefer `context='Form Group'`; otherwise severity `absent > late > excused > present`; keep latest `timestampTaken`. | connector |
| G1.4 | Vaccination: add `msoe_student_health` table or a `gibbonCustomField` mapping; default **`missing`** when absent; never `up_to_date`. | `schema.sql`, connector, `sis_adapter._normalize_vaccination` |
| G1.5 | Leave sync: `gibbonStaffAbsence` + `gibbonStaffAbsenceDate` → `leave_requests`; coverage rows → staff availability. | connector |
| G1.6 | Timetable/class mapping: `gibbonCourseClass`, `gibbonCourseClassPerson`, `gibbonTTDayRowClass` → a `timetable_slots` table (or `staff.assigned`). Needed for real period counts. | `schema.sql`, connector |
| G1.7 | Fee dedupe/status: one row per `(invoice, student)`; map `Pending/Issued/Paid/Paid - Partial/Cancelled/Refunded` to canonical statuses; compute overdue days. | connector |
| G1.8 | Curriculum: configurable per school/year group (British/IB/CBSE/MoE) instead of hardcoded British. | connector + manifest |
| G1.9 | Tests with synthetic fixtures for every mapping; no live DB required. | `test_gibbon_mapping.py` |

**Acceptance**

- A fixture student with two parents yields the priority parent's email/phone.
- A fixture teacher with two courses yields both subjects; no "Mathematics" default.
- Two attendance logs on the same day yield one canonical row with the correct status.
- A student with no vaccination data yields `missing`, and the compliance service can flag it.
- `python -m pytest test_gibbon_mapping.py` (or the existing script style) passes.

---

### Phase G2 — Build the real frontend

**Goal:** a usable product surface for all four services.

| Task | Work | Files |
|---|---|---|
| G2.1 | Scaffold React + Vite + TypeScript; app shell, routing, design tokens, layout. | `web/` |
| G2.2 | API client generated from OpenAPI; typed responses; loading/empty/error components. | `web/src/api/` |
| G2.3 | Dashboard: health, connector status, ROI, pending approvals. | `web/src/pages/Dashboard` |
| G2.4 | Compliance: filters, risk queue, student detail, clause evidence, draft preview, approve/reject. | `web/src/pages/Compliance` |
| G2.5 | Curriculum: lesson-plan form, alignment score, gaps, citations. | `web/src/pages/Curriculum` |
| G2.6 | Substitutes: leave form, ranked candidates, recommended substitute, approve. | `web/src/pages/Substitutes` |
| G2.7 | Executive: query, cited graph evidence, refusal state. | `web/src/pages/Executive` |
| G2.8 | Approvals inbox + audit log + ROI report. | `web/src/pages/Approvals`, `Audit` |
| G2.9 | Graph viewer: nodes/edges from a new `/api/v1/graph/paths` endpoint. | `web/src/components/GraphView`, `main.py` |
| G2.10 | `?embed=1` mode; responsive; keyboard/a11y; no external CDNs. | `web/` |

**Backend additions needed**

- `GET /api/v1/students/{id}` — full evidence bundle.
- `GET /api/v1/graph/paths?school_id=&risk_type=` — nodes/edges.
- `GET /api/v1/me` — role, school, permissions.
- `POST /api/v1/auth/gibbon` — token exchange.
- `GET /api/v1/letters/{id}.pdf` (optional P1) — printable letter.
- SSE or polling for approvals (polling is fine for v1).

**Acceptance**

- Every screen works against synthetic data.
- No console errors; no API key in browser storage.
- Playwright smoke: dashboard → compliance → approve → approvals → audit.
- Lighthouse accessibility ≥ 90 on the main screens.

---

### Phase G3 — Embed in Gibbon with SSO

**Goal:** a logged-in Gibbon user opens the dashboard and sees the product, not Swagger.

| Task | Work | Files |
|---|---|---|
| G3.1 | Add `POST /api/v1/auth/gibbon`: verify HMAC over `{person_id, role, school_id, ts, nonce}` with `MSOE_GIBBON_SHARED_SECRET`; reject expired/replayed; issue short-lived session. | `main.py`, `auth_gibbon.py` |
| G3.2 | Add `GET /api/v1/me` and role/permission mapping (admin/principal/compliance/teacher). | `main.py` |
| G3.3 | Middleware accepts either `X-API-Key` (service) or session cookie/bearer (browser). Keep `/health` public. | `main.py` |
| G3.4 | PHP module: `moduleFunctions.php` (config, token signing, role map), `msoeDashboard.php` (access check, token, full-page iframe), `msoeDashboard.css`. | `gibbon/modules/MSOE Dashboard/` |
| G3.5 | Set CORS to the Gibbon origin only; `Content-Security-Policy: frame-ancestors http://127.0.0.1:8080`; no wildcard. | `main.py` |
| G3.6 | Prefer reverse proxy `/alchemist/*` on the Gibbon origin for cookie-based auth; keep iframe as fallback. Document both. | `gibbon_build/`, docs |
| G3.7 | Branding: logo, colours, locale (English/Arabic) via manifest. | `web/`, `client.manifest.yml` |
| G3.8 | Verify no API key or long-lived secret appears in the page source or browser storage. | test |

**Acceptance**

- Login as `msoe_admin` → menu shows **MSOE Dashboard** → page renders the SPA.
- The SPA calls `/api/v1/me` and shows the correct role.
- A teacher cannot see compliance/executive if not permitted.
- No CORS or `X-Frame-Options` errors.
- Works after a container restart.

---

### Phase G4 — Close the loop: approved write-back

**Goal:** approval actually changes Gibbon, not a simulation.

| Task | Work | Files |
|---|---|---|
| G4.1 | Add `integrations/gibbon/write.py` with three operations: `create_leave_request`, `assign_substitute`, `create_messenger_draft`. Use a dedicated MySQL user with only the needed INSERT/UPDATE grants. | `integrations/gibbon/` |
| G4.2 | `create_leave_request` → `gibbonStaffAbsence` + `gibbonStaffAbsenceDate` (status `Pending Approval` or `Approved` per policy; `coverageRequired='Y'`). | adapter |
| G4.3 | `assign_substitute` → `gibbonStaffCoverage` + `gibbonStaffCoverageDate` (status `Requested`/`Accepted`; `requestType='Assigned'`). | adapter |
| G4.4 | `create_messenger_draft` → `gibbonMessenger` (`status='Draft'`, `email='Y'`) + target/receipt rows; do **not** auto-send. | adapter |
| G4.5 | Add `action_outbox` table: `idempotency_key`, `action_id`, `target`, `payload`, `status`, `attempts`, `last_error`, `result`. | `schema.sql` |
| G4.6 | Rewire `execute_approval` to dispatch to the adapter, record the outbox row, and audit `EVENT_SIDE_EFFECT` with the real result. | `main.py` |
| G4.7 | Add a MailHog service for the demo; `send_notification` writes an email to MailHog and records the message id. | `docker-compose.yml`, adapter |
| G4.8 | Idempotency: repeated approval returns the stored result; adapter writes are transactional; failures mark `FAILED` with a retry path. | adapter + outbox |
| G4.9 | Tests against a disposable MySQL schema or fixtures; assert no duplicate rows on retry. | `test_gibbon_writeback.py` |

**Acceptance**

- Approve a leave request → a `gibbonStaffAbsence` row exists with the correct person/date.
- Approve a substitute → a `gibbonStaffCoverage` row exists.
- Approve a parent letter → a `gibbonMessenger` draft exists **and** a MailHog email is visible.
- Audit log shows `APPROVED` + `EXECUTED` with the real table/id.
- Approving the same action twice does not duplicate rows.
- A failed write is visible in the outbox and does not silently disappear.

---

### Phase G5 — Make sync operational

| Task | Work | Files |
|---|---|---|
| G5.1 | Add a `sync` loop (compose sidecar or `python gibbon_bridge.py --watch --interval 300`). | `scripts/gibbon/sync_loop.py` |
| G5.2 | Add `GET /api/v1/sis/status` enrichment: last success, last error, counts, watermark. | `main.py`, `sis_adapter` |
| G5.3 | Surface connector health on the dashboard. | `web/` |
| G5.4 | Retry/backoff + dead-letter for sync and outbox. | worker |
| G5.5 | Add `make sync`, `make demo`, `make test`, `make first-run`. | `Makefile` |
| G5.6 | Optional: a Gibbon event hook or polling for changes. | P2 |

**Acceptance**

- A new Gibbon student appears in Alchemist within the interval.
- The dashboard shows last sync time and any error.
- No manual bridge needed for the demo.

---

### Phase G6 — Prove it end-to-end

| Task | Work | Files |
|---|---|---|
| G6.1 | Synthetic dataset: 50 students, parents, 10 staff, attendance, fees, absences, timetable. No real PII. | `fixtures/gibbon/` |
| G6.2 | Playwright E2E: login → dashboard → compliance → approve → verify Gibbon row/email → audit. | `web/e2e/` |
| G6.3 | Python integration tests: auth, mappings, write-back, idempotency. | `test_*.py` |
| G6.4 | Upgrade `probe_dashboard.py` to assert SPA content and API calls, not iframe count. | `probe_dashboard.py` |
| G6.5 | Record evidence: logs, screenshots, counts, runbook. | `evidence/` |
| G6.6 | Clean-machine first run: clone → bootstrap → up → demo. | docs |

**Acceptance**

- One command from a clean checkout to a working demo.
- All tests green; evidence committed.
- A non-technical reviewer can click through the four services.

---

### Phase G7 — Extract the reusable layer

| Task | Work |
|---|---|
| G7.1 | Define a `HostAdapter` interface: `launch_token`, `read_roster`, `write_leave`, `write_coverage`, `write_message`, `theme`. |
| G7.2 | Move Gibbon specifics behind `integrations/gibbon/`; keep `web/` host-agnostic. |
| G7.3 | Manifest-driven config: host URL, launch secret env name, role map, branding, policy pack. |
| G7.4 | Security hardening: TLS, secrets management, rate limits, CSRF, CSP, least-privilege DB user. |
| G7.5 | Docs: README, architecture, security, DPA/DPIA notes, license check (Gibbon GPLv3). |

**Acceptance**

- A second SIS can implement the adapter without touching `web/`.
- The same SPA renders in Gibbon and in a second host (e.g. Frappe Education later).

---

## 8. Definition of Done

A first run is "complete" when all of these are true:

- [ ] `podman compose up -d` brings up Gibbon, MySQL, Postgres, Neo4j, API, and MailHog; all healthy.
- [ ] `gibbon/` is a reproducible pinned checkout; no dangling gitlink.
- [ ] Gibbon login works; the **MSOE Dashboard** module is visible and 200s.
- [ ] The module renders the SPA full-page; no API key in the browser.
- [ ] SSO maps Gibbon user/role to Alchemist session/permissions.
- [ ] All four services are usable from the UI: compliance, curriculum, substitutes, executive.
- [ ] Compliance shows a student, the governing clause, the draft, and an approval action.
- [ ] Approving a leave request writes `gibbonStaffAbsence` + date.
- [ ] Approving a substitute writes `gibbonStaffCoverage` + date.
- [ ] Approving a parent letter creates a Gibbon Messenger draft and a MailHog email.
- [ ] Every approval and side effect appears in `/api/v1/audit/log`.
- [ ] Re-approving is idempotent; failures are visible and retryable.
- [ ] Sync is automatic and its status is visible.
- [ ] Mapping tests prove parents, staff subjects, attendance aggregation, and vaccination honesty.
- [ ] Playwright E2E passes from a clean stack.
- [ ] The demo uses synthetic data only.

**Not required for "first run" but required before a real school:** TLS, production secrets, least-privilege DB users, rate limiting, CSRF review, DPA/DPIA, retention/deletion propagation, and a security review.

---

## 9. Risks and decisions

| Risk / decision | Recommendation |
|---|---|
| **Direct SQL writes vs PHP adapter** | Reads: direct SQL. Writes: a Gibbon-side PHP adapter using Gibbon's own tables/validation, behind a service token. Direct SQL writes only for the mock/demo. |
| **Iframe vs reverse proxy** | Iframe for the first pilot (one menu item, no server change). Reverse proxy `/alchemist/*` for production (cookies, CSP, seamless URL). |
| **Vaccination source** | Decide with the school: custom field, health system, or explicit `missing`. Never fake `up_to_date`. |
| **Gibbon version** | Pin `v31.0.00` (`65f86bf…`). Do not track `main`. |
| **Gibbon license** | GPLv3. Integrate via module/iframe/API; do not fork the core. Get counsel before distribution. |
| **Data duplication** | Alchemist stores a derived copy. Needs DPA/DPIA, retention, deletion propagation, and residency review. |
| **"Complete" scope** | Treat G0–G6 as **pilot-complete**. G7 is production-complete. Do not promise production on a first run. |
| **Parent letters** | Default to a **draft**, not an auto-send. Use MailHog for the demo; real SMTP only with explicit approval. |
| **Existing DB data** | Dump before recreating containers. The current `gibbon_db` uses an anonymous volume. |

---

## 10. Immediate next actions

1. **Preserve the existing databases** (dump `gibbon_db` and `msoe_postgres` to `/tmp/opencode/`).
2. **Restore Gibbon** at `65f86bf…` into `gibbon/` and add `.gitmodules` or a bootstrap script.
3. **Build** `gibbon-app:latest` and `msoe-api:latest`; bring up the stack; verify five healthy containers.
4. **Recreate the module files** and prove the old iframe path 200s.
5. **Run the bridge** and confirm counts.
6. **Then start G1** (data correctness) before G2 (frontend) — otherwise the UI will look right while the risk data is wrong.

---

## 11. Appendix — exact first-run commands (target state)

```bash
# 0. Preserve existing data (before any container recreation)
mkdir -p /tmp/opencode
podman exec gibbon_db mysqldump -uroot -pmsoe_root_2026 --databases gibbon \
  > /tmp/opencode/gibbon_live_$(date +%Y%m%d).sql
podman exec msoe_postgres pg_dump -U msoe_admin -d msoe_db \
  > /tmp/opencode/msoe_live_$(date +%Y%m%d).sql

# 1. Restore Gibbon source
git submodule add https://github.com/GibbonEdu/core.git gibbon
git -C gibbon checkout 65f86bf061fa6e5d6d748b00df51b134a5b32cc0

# 2. Build images (no compose build: entries today)
podman build -t msoe-api:latest .
podman build -t gibbon-app:latest -f gibbon_build/Dockerfile gibbon_build

# 3. Bring up
podman compose up -d
podman ps --format 'table {{.Names}}\t{{.Status}}'

# 4. Bootstrap Gibbon (inside the PHP container)
podman exec gibbon_app composer install --no-dev --no-interaction
podman exec gibbon_app php -r '/* write config.php from env */'

# 5. Load schema/demo if the volume is empty
podman exec -i gibbon_db mysql -uroot -pmsoe_gibbon_root_2026 gibbon < gibbon.sql
podman exec -i gibbon_db mysql -uroot -pmsoe_gibbon_root_2026 gibbon < gibbon_demo.sql

# 6. Bootstrap settings + module + bridge
podman exec msoe_api python gibbon_bootstrap_settings.py
podman exec msoe_api python gibbon_install_msoe_module.py
podman exec msoe_api python gibbon_seed_demo_ops.py
podman exec msoe_api python gibbon_bridge.py

# 7. Verify
podman exec msoe_api python probe_dashboard.py
podman run --rm --network msoe_default \
  -v "$PWD/test_api.py:/tmp/test_api.py" \
  -e BASE=http://msoe_api:8000 \
  python:3.12-slim python -u /tmp/test_api.py
```

> The exact compose service names are `postgres`, `neo4j`, `api`, `gibbon_db`, `gibbon_app`; container names are `msoe_postgres`, `msoe_neo4j`, `msoe_api`, `gibbon_db`, `gibbon_app`.

### Environment variables to add

| Variable | Purpose |
|---|---|
| `MSOE_GIBBON_SHARED_SECRET` | HMAC secret for the Gibbon → Alchemist launch token |
| `MSOE_GIBBON_BASE_URL` | Public Gibbon URL for CSP/CORS |
| `MSOE_WEB_URL` | Public Alchemist SPA URL for the module iframe |
| `GIBBON_WRITE_USER` / `GIBBON_WRITE_PASSWORD` | Least-privilege MySQL user for write-back |
| `MAILHOG_HOST` / `MAILHOG_PORT` | Demo SMTP sink |
| `MSOE_SESSION_TTL_S` | Browser session lifetime |
| `MSOE_VACCINATION_SOURCE` | `custom_field` / `external` / `missing` |

---

## 12. What this plan deliberately does not do

- It does not replace Gibbon with a new SIS.
- It does not fork Gibbon core.
- It does not auto-send real parent emails.
- It does not claim vaccination coverage Gibbon cannot prove.
- It does not treat the static proof book as a product UI.
- It does not require the school's custom ERP for the first run.

The first run is a **Gibbon-hosted, synthetic-data, end-to-end demo** with real writes into Gibbon's own tables. That is the shortest honest path to "Alchemist is integrated with a school system."

---

## 13. Implementation Guardrails & Loophole Fixes (G1–G7)

Follow these exact code-level contracts during G1–G7 to avoid schema, constraint, and regression traps discovered during baseline verification:

1. **G1.4 Vaccination (`missing` vs `test_fixes.py` snapshot):**
   - `sis_adapter.py:698` only flags `vax in {"expired", "partial"}` in `pg_risk_students`, and `build_knowledge_graph.py` only creates `RiskFlag` edges for `expired`/`partial`.
   - Update `connectors/gibbon/connector.py` (both `fetch_students` line 144 and `fetch_persons_by_ids` line 363) to emit `'missing'` (or read from `gibbonCustomField` / `gibbonPersonMedical` when present) instead of `'up_to_date'`, and update `sis_adapter._normalize_vaccination()` default to `'missing'`.
   - **Important:** Do NOT alter `fixtures/fixes/pre_fix_compliance_default.json` or break `test_fixes.py` (FX.4). If `missing` is added to `flag_vax`, verify `test_fixes.py` still passes or gate `missing` under a dedicated `VACCINATION_MISSING` / Gibbon-cohort rule.
2. **G1.7 Multi-child Family Fee Fan-out (`fee_ledgers_school_invoice_uidx`):**
   - `schema.sql:100` enforces `UNIQUE (school_id, invoice_number)`.
   - In `connectors/gibbon/connector.py:262`, `CONCAT('INV-', inv.gibbonFinanceInvoiceID)` produces the same `invoice_number` for every sibling in a family, causing `sis_adapter.sync_fees()` (`ON CONFLICT (school_id, invoice_number) DO UPDATE SET student_id = EXCLUDED.student_id`) to overwrite one sibling's fee row with the next.
   - **Fix:** Emit `CONCAT('INV-', inv.gibbonFinanceInvoiceID, '-', fc.gibbonPersonID)` as `invoice_number` so each `(invoice, student)` pair is unique and idempotent.
3. **G1.2 Staff ID & Subject Mapping (`gibbonStaff` vs `gibbonPerson`):**
   - `connectors/gibbon/connector.py:183` currently emits `p.gibbonPersonID AS source_staff_id` and `'Mathematics' AS subjects` (a string), while `connectors/gibbon/field_maps.py:42` maps `"gibbonStaffID": "source_staff_id"`.
   - Keep `p.gibbonPersonID` as `source_staff_id` (since `gibbonCourseClassPerson`, `gibbonDepartmentStaff`, `gibbonStaffAbsence`, and `gibbonStaffCoverage` all key on `gibbonPersonID`), update `STAFF_FIELD_MAP` to accept `source_staff_id`/`gibbonPersonID`, and return `subjects` as a list/comma-separated string from `GROUP_CONCAT(DISTINCT c.name)` (falling back to department name, never hardcoded `'Mathematics'`).
4. **G3.4 / G3.5 Gibbon `X-Frame-Options` vs Iframe:**
   - Gibbon sets `header('X-Frame-Options: SAMEORIGIN');` in `gibbon/src/Session/SessionFactory.php:88`, which applies to Gibbon's own responses.
   - When `msoeDashboard.php` embeds the Alchemist SPA (`:8000` or `/alchemist/*`) inside an `<iframe>`, the **Alchemist API/SPA response** must set `Content-Security-Policy: frame-ancestors http://127.0.0.1:8080 http://localhost:8080` and must not send `X-Frame-Options: DENY`.
5. **G4.1–G4.6 Write-back Schema & Action Staging:**
   - **Substitute staging:** `substitute_dispatch` (`main.py:1650`) currently calls `guardrail.block_write("CREATE_LEAVE_REQUEST", ...)` (which stages in `approval_store`), but returns `schedule_update` (`UPDATE_SCHEDULE`) as a plain dict without calling `approval_store.register()`. Stage `UPDATE_SCHEDULE` (or include `proposed_substitute_id` inside the `CREATE_LEAVE_REQUEST` execution flow) so approving substitute dispatch actually triggers `assign_substitute`.
   - **ID resolution:** `approval_actions.payload` stores Postgres surrogate IDs (`student_id`, `staff_id`). The Gibbon write adapter (`integrations/gibbon/write.py`) must look up `source_student_id` / `source_staff_id` (`gibbonPersonID`, 10-digit zero-padded) from Postgres before inserting into MySQL.
   - **MySQL NOT NULL columns with no default:**
     - `gibbonStaffAbsence`: requires `gibbonStaffAbsenceTypeID` (query `SELECT gibbonStaffAbsenceTypeID FROM gibbonStaffAbsenceType LIMIT 1`, e.g. `000001`), `gibbonSchoolYearID` (query current school year `SELECT gibbonSchoolYearID FROM gibbonSchoolYear WHERE status='Current' LIMIT 1`), `gibbonPersonID`, `gibbonPersonIDCreator`, `notificationList=''`, `comment=''`, `commentConfidential=''`, `notesApproval=''`, `googleCalendarEventID=''`.
     - `gibbonStaffCoverage`: requires `gibbonSchoolYearID`, `gibbonPersonID` (absent staff or requester), `gibbonPersonIDStatus` (actor/creator), `gibbonPersonIDCoverage` (substitute `gibbonPersonID`), `requestType='Assigned'`, `status='Requested'`.
     - `gibbonMessenger`: requires `gibbonSchoolYearID`, `status='Draft'`, `email='Y'`, `subject` (≤60 chars), `body`, `gibbonPersonID` (creator), `emailReport=''`, `smsReport=''`.
   - **Idempotency (`execute_approval`):** `main.py:890` currently raises HTTP 409 when `record["status"] != "PENDING_HUMAN_APPROVAL"`. For G4.8 ("Approving the same action twice does not duplicate rows; repeated approval returns the stored result"), return the stored `ApprovalExecuteResponse` (HTTP 200) when `record["status"] == "EXECUTED"` and `body.decision == "approve"`, backed by `action_outbox.idempotency_key`.
6. **Linux / Podman + SELinux Rules (Do Not Regress):**
   - Keep `:z` on `./gibbon` bind mounts in `docker-compose.yml` and `scripts/gibbon/bootstrap.sh` (never `:Z`, which locks MCS labels to a single container).
   - Keep `gibbon/` in `.dockerignore` (and keep `schema.sql` un-ignored) so `podman build -t msoe-api:latest .` stays fast (~2s).
   - Run `bash .claude/validate.cmd` after every phase and extend it with new phase gates (`test_gibbon_mapping.py`, `test_gibbon_writeback.py`, etc.).


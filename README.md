# Alchemist

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

**Current intelligence program:** [Agentic Alan v3](docs/planning/alan/AGENTIC-ALAN-FINAL-PLAN.md) — an iterative school agent with governed school data, durable goals, proactive events and an agent-first UI. Operator notes: [docs/agentic-alan.md](docs/agentic-alan.md). The frozen v2.0 build remains historical.

> **Championship judges — start here.** The submission pack is
> [`submission/`](submission/): [judge guide](submission/JUDGE_GUIDE.md),
> [readiness report](submission/READINESS_REPORT.md),
> [agent card](submission/AGENT_CARD.md),
> [architecture](submission/ARCHITECTURE.md) and
> [limitations](submission/LIMITATIONS_AND_DISCLOSURES.md).
>
> Local one-command demo: **`make judge-demo`** → open
> `http://127.0.0.1:8000/app/plugin` and use the synthetic key
> `demo-api-key-2026`. All data is synthetic; nothing is sent or written
> without a named human approval. On a fresh clone, first
> `cp env.example .env` and set an `OPENROUTER_API_KEY`; the default model is a
> free variant, and the whole catalogue is selectable.

### Built vs planned

**Built:** agentic Chat/Cowork planning, 52 read/propose tools, governed
`school.query`, policy-pack grounding, structured outcomes with evidence,
DOCX/PDF/XLSX/PPTX artifacts, side preview and versioned find-and-replace
edits, proposals, approval gate and replay-safe outbox, proactive Pulse events,
and the Alan command center with progress boards.

**Planned / human-only:** public hosted judge URL and credentials, file
uploads, per-school event concurrency, a clean 27/30 held-out run, user
interviews and business validation. See
[`submission/LIMITATIONS_AND_DISCLOSURES.md`](submission/LIMITATIONS_AND_DISCLOSURES.md).

Alchemist is a school-operations layer that sits beside an existing SIS. It
pulls a canonical roster into PostgreSQL, reasons over policy, and stages every
external write as a human approval. The browser app can be embedded by the SIS
or served directly.

The default demo host is **synthetic** — `make demo-fast` needs no
PHP/MySQL/Apache. **Gibbon v31** remains the reference full-stack host and is
selectable with `make demo-gibbon`; both sit behind the same `HostAdapter`.

## Clinic automation (CLINIC-1)

The clinic is a **closed episode** system, not a message trigger:

```text
trigger → coded record → consent/allergy check → evidence
        → human decision → outcome → attendance reconciliation → pattern
```

It covers five loops a messaging tool cannot:

1. **Attendance reconciliation** — a clinic visit writes the attendance effect
   through the approval gate instead of leaving the student “absent”.
2. **Medication safety** — signed, unexpired parental consent plus an allergy
   check. Missing/expired consent is a hard refusal; `force` cannot bypass it.
3. **Pattern detection** — repeat visits, possible outbreak, safeguarding/
   injury repetition, absence correlation and incomplete episodes.
4. **Evidence** — hash-stamped clinic logbook and draft incident reports.
5. **Grounded parent message** — coded episode facts, approval-gated, localized,
   never a diagnosis.

```bash
make demo-fast
make clinic-seed     # synthetic CLINIC-DEMO-* students only
make e2e-clinic      # refusal -> consent -> approval -> attendance -> evidence
```

Open <http://127.0.0.1:8000/app/clinic>. Evidence:
`evidence/clinic/clinic-result.json`; detail: [`docs/clinic.md`](docs/clinic.md).

## AI grading (GRADING-1)

The grading engine is the school's own record, not an Alef exporter:

```text
assessment + mark scheme → submission → per-question evidence
        → human moderation → approval-gated publish → analytics
```

Objective questions grade deterministically; structured/essay answers use the
rubric engine with a deterministic offline fallback. Every mark carries
evidence, confidence and review reasons. A scan without a transcript or a
low-confidence answer enters the moderation queue instead of guessing. There is
no automatic publication: `PUBLISH_GRADING_RESULT` is approved by a human and
writes one local `grade_submissions` row with source `alchemist_grading`.

```bash
make demo-fast
make grading-seed    # synthetic GRADING-DEMO-* students only
make e2e-grading     # evidence -> moderation -> publish approval -> analytics
```

Open <http://127.0.0.1:8000/app/grading>. Evidence:
`evidence/grading/grading-result.json`; detail: [`docs/grading.md`](docs/grading.md).

## Stack

| Service | Purpose |
| --- | --- |
| `msoe_api` | FastAPI app: Alan agent, compliance, curriculum, grading, substitutes, clinic, approvals, audit, graph, SIS status |
| `msoe_postgres` | Canonical roster, clinic episodes, grading record, approvals, outbox, audit |
| `msoe_neo4j` | Graph-grounded policy and risk queries |
| `gibbon_app` + `gibbon_db` | Reference SIS (PHP/Apache + MySQL) — optional `gibbon` profile |
| `msoe_sync` | Unattended Gibbon roster sync — optional `gibbon` profile |
| `mailhog` | Local sink for approved parent notifications |

## Quick start (Fedora, Podman)

The synthetic stage (default):

```bash
make demo-fast       # Postgres + Neo4j + API + MailHog, synthetic, no Gibbon
```

The full Gibbon stack (optional):

```bash
make first-run       # build + restore Gibbon, run the release gate,
                     # then leave the synthetic demo ready
# or, once the images exist:
make demo-gibbon
```

Open:

- Alchemist SPA: <http://127.0.0.1:8000/app/>
- Alchemist API docs: <http://127.0.0.1:8000/docs>
- Gibbon (only with `make demo-gibbon`): <http://127.0.0.1:8080/>
- MailHog: <http://127.0.0.1:8025/>

Judge path after changing code or the web bundle:

```bash
make build-api       # rebuild the API image with the current web/dist
make judge-demo      # start it with the durable worker on
```

`judge-demo` builds the API image only when it is missing; `build-api` is the
explicit rebuild. Reviewer click-through and troubleshooting:
[`docs/first-run.md`](docs/first-run.md).

## Host adapter

`integrations/host.py` defines the `HostAdapter` protocol:

```text
launch_token()  verify_launch_token()  read_roster()
write_leave()   write_coverage()       write_message()  theme()
```

`main.py` and `web/` only use the protocol. Gibbon-specific signing, SQL table
names, MailHog delivery, and theme values live in `integrations/gibbon/`. The
synthetic host lives in `integrations/synthetic.py`.

`client.manifest.yml` defaults to the synthetic host; the Gibbon profile uses
`fixtures/host/gibbon.manifest.yml`. A manifest drives the host name, launch
parameter and secret environment-variable **name**, exchange path, role map,
branding, and policy pack. Manifests never contain secret values.

See [`docs/architecture.md`](docs/architecture.md).

## Security

Cookie-authenticated mutations require `X-MSOE-CSRF`; bearer sessions and
service keys do not. API auth exchanges and general API calls have separate
rate limits. CSP limits framing to configured origins. The reference deployment
intentionally documents, rather than silently enabling, TLS and a secrets
manager.

See [`docs/security.md`](docs/security.md) for TLS/secrets guidance,
least-privilege database roles, DPA/DPIA notes, and the Gibbon GPLv3 boundary.

## Tests

The Python gate assumes no live durable worker; if `make judge-demo` is running,
`podman stop msoe_api` first (the Postgres/Neo4j containers can stay up).

```bash
podman stop msoe_api      # only if judge-demo is running
make test                 # default-stack suite
make test-full            # release gate: + Gibbon writeback/sync
npm --prefix web test     # 283 Vitest cases
make e2e-agent            # agent home, composer, no external action control
make e2e-sinker           # historical portal sinker proof (not in the judge path)
make e2e-clinic           # clinic refusal -> consent -> approval -> evidence
make e2e-grading          # grading evidence -> moderation -> publish approval
make offline              # the offline/hotspot switch; asserts /health
make coldstart            # 20 measured cold-start runs -> evidence/g7/
make evidence             # full G6 browser E2E (needs `make demo-gibbon`)
```

The browser E2E requires Playwright Chromium (`npx playwright install chromium`).
`make test-full` switches to the Gibbon profile and restores the synthetic
demo stack when it finishes.

## Documentation

- [`docs/STAGE-RUNBOOK.md`](docs/STAGE-RUNBOOK.md) — the one-page stage runbook
- [`docs/QA-CHEAT-SHEET.md`](docs/QA-CHEAT-SHEET.md) — judge Q&A with proofs
- [`docs/first-run.md`](docs/first-run.md) — clean-machine runbook
- [`ALCHEMIST-PROOF-BOOK-v2.html`](ALCHEMIST-PROOF-BOOK-v2.html) — live trace, screenshots and the invariant gate
- [`docs/clinic.md`](docs/clinic.md) — clinic episodes, safety gates and patterns
- [`docs/grading.md`](docs/grading.md) — assessment → evidence → moderation → publish gate
- [`docs/architecture.md`](docs/architecture.md) — components, layers, adapter flow
- [`docs/security.md`](docs/security.md) — hardening, privacy, licensing
- [`docs/email-transport.md`](docs/email-transport.md) — one approval-gated outbound email path (SMTP or Gmail)
- [`docs/composio-setup.md`](docs/composio-setup.md) — school IT handover: connect Gmail through Composio
- [`docs/gibbon-sso.md`](docs/gibbon-sso.md) — SSO wire contract
- [`docs/gibbon-writeback.md`](docs/gibbon-writeback.md) — approved writes
- [`docs/gibbon-operations.md`](docs/gibbon-operations.md) — sync and grants
- [`scripts/capture-portal-snapshot.sh`](scripts/capture-portal-snapshot.sh) — staff-run, human-reviewed portal snapshot refresh (never CI/stage)

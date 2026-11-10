# Alchemist

Alchemist is a school-operations layer that sits beside an existing SIS. It
pulls a canonical roster into PostgreSQL, reasons over policy, and stages every
external write as a human approval. The browser app can be embedded by the SIS
or served directly.

The default demo host is **synthetic** — `make demo-fast` needs no
PHP/MySQL/Apache. **Gibbon v31** remains the reference full-stack host and is
selectable with `make demo-gibbon`; both sit behind the same `HostAdapter`.

## Stack

| Service | Purpose |
| --- | --- |
| `msoe_api` | FastAPI app: compliance, curriculum, substitutes, executive, approvals, audit, graph, SIS status |
| `msoe_postgres` | Canonical roster, approvals, outbox, audit |
| `msoe_neo4j` | Graph-grounded policy and risk queries |
| `gibbon_app` + `gibbon_db` | Reference SIS (PHP/Apache + MySQL) — optional `gibbon` profile |
| `msoe_sync` | Unattended Gibbon roster sync — optional `gibbon` profile |
| `mailhog` | Local sink for approved parent notifications |

## Quick start (Fedora, Podman)

The synthetic stage (default):

```bash
make demo-fast       # Postgres + Neo4j + API + MailHog, offline, no Gibbon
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

Reviewer click-through and troubleshooting: [`docs/first-run.md`](docs/first-run.md).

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

```bash
make test                 # default synthetic stack (211 tests)
make test-full            # release gate: + Gibbon writeback/sync (224 tests)
npm --prefix web test     # 33 Vitest cases
make e2e-agent            # Agent beat (trace, refusal, approval/curfew hold)
make e2e-sinker           # split-screen portal, drift -> 409, recovery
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
- [`docs/architecture.md`](docs/architecture.md) — components, layers, adapter flow
- [`docs/security.md`](docs/security.md) — hardening, privacy, licensing
- [`docs/gibbon-sso.md`](docs/gibbon-sso.md) — SSO wire contract
- [`docs/gibbon-writeback.md`](docs/gibbon-writeback.md) — approved writes
- [`docs/gibbon-operations.md`](docs/gibbon-operations.md) — sync and grants
- [`scripts/capture-portal-snapshot.sh`](scripts/capture-portal-snapshot.sh) — staff-run, human-reviewed portal snapshot refresh (never CI/stage)

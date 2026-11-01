# Clean-machine first run

This is the shortest path from a fresh checkout to a working Gibbon-first demo.
It assumes a Fedora workstation and rootless Podman.

## Prerequisites

On the host:

- `podman` and `podman-compose` (the Makefile uses `podman compose`)
- `make`, `git`, `python3`, `node`/`npm`, `curl`, and `envsubst` (gettext)
- Network access for the first run: image pulls and the Gibbon v31 checkout

Playwright browsers are only needed for the automated browser test:

```bash
npx --prefix web playwright install chromium
```

The demo credentials are local fixtures, not production secrets. Override the
HMAC secret and API keys through the environment for any shared deployment.

## One command

```bash
make first-run
```

That target performs, in order:

1. `npm install` and the Vite production build (`web/dist`)
2. `podman build` for the API and Gibbon images
3. `podman compose up -d`
4. PostgreSQL schema restore, least-privilege write-back grants, Gibbon
   bootstrap (including the SSO dashboard module), and the demo operations seed
5. one Gibbon → MSOE bridge run
6. `probe_dashboard.py`, which logs into Gibbon, exchanges the SSO assertion,
   and verifies the SPA shell, `/me`, `/sis/status`, assets, and CSP
7. the Python integration suite

The first run takes several minutes. Later runs only need:

```bash
make demo
```

## Click-through for a reviewer

| Service | URL | What to do |
|---|---|---|
| Gibbon | <http://127.0.0.1:8080> | Log in as `msoe_admin` / `msoe_admin_2026` |
| Alchemist dashboard | Gibbon → **MSOE Dashboard** | The SPA opens inside the module |
| MailHog | <http://127.0.0.1:8025> | Read approved parent notifications |
| API docs / health | <http://127.0.0.1:8000/docs> · `/health` | Inspect the service contract |

Inside the dashboard, a reviewer can run a compliance scan, open **Approvals**
and approve a parent notification, then open **Audit** and see both the
approval decision and the executed side effect. The approved email appears in
MailHog.

## Proof

```bash
make test       # synthetic dataset + API + write-back + sync tests
make probe      # authenticated SPA/API probe
make e2e        # browser path; writes evidence/g6/playwright.log
make evidence   # e2e + probe, refreshing evidence/g6/
```

`evidence/g6/` holds the screenshots, Playwright log, probe log, and
`e2e-result.json` with the action ID, outbox row, Gibbon row IDs, MailHog
message ID, and audit entry IDs.

## Troubleshooting

- **Port already in use** — the stack needs 8000, 8080, 8025, 5432, 3306,
  7474, and 7687. Stop the conflicting process or container.
- **`relation "students" does not exist`** — the restore step did not finish;
  re-run `make restore-db` with the stack up.
- **Dashboard shows an old page** — run `make bootstrap`; it copies the
  current SSO module and CSS into `gibbon/modules/MSOE Dashboard/`.
- **SSO falls back to the service-key prompt** — the API and Gibbon containers
  must share `MSOE_GIBBON_SHARED_SECRET`, and the browser must use
  `127.0.0.1:8080` or `localhost:8080` (the CSP frame allow-list).
- **Playwright cannot find a browser** — install Chromium as shown above.
- **A notification write fails** — the demo database contains seed-only
  students that have no Gibbon person. The E2E test selects a notification
  whose parent email exists in Gibbon; operators should do the same.
- **Full reset** — `podman compose down -v` deletes the demo volumes and all
  local data. Use it only when a clean slate is intended.

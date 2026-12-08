# Deployment plan for the judge link

Alan is a FastAPI app with PostgreSQL, an optional Neo4j graph and a durable
worker. Netlify and Cloudflare Pages can host the built React files, but they
cannot run the Python API, the model calls, the approval gate or the worker. A
working judge link must point at the API, which serves the SPA at `/app`.

## Path: Fly.io Frankfurt (`fra`)

Fly.io no longer offers a UAE region (`dxb` is gone; the platform lists 17
regions, none in the Middle East). The public judge demo is synthetic-only and
runs in Frankfurt. `residency_check.py` accepts `eu-central` **only** while
`MSOE_SYNTHETIC_DEMO=on`, so `/health` reports
`residency.mode = synthetic-demo` instead of claiming a UAE region. A
production deployment still requires `uae-north` or `uae-central`.

The repository includes `fly.toml`, a multi-stage `Dockerfile` that builds the
SPA inside the image, and a `DATABASE_URL` adapter in `alan/ddl.py`.

### First deploy

The fast path is the script. It creates the app, the volume, the database,
sets the secrets, deploys, seeds and smoke-tests, and is safe to re-run:

```bash
fly auth login          # once, on your machine
./scripts/deploy_fly.sh --check   # preflight, changes nothing
./scripts/deploy_fly.sh
```

The judge credential is generated once and kept in
`~/.config/alan/judge-key`; the script prints it at the end. The OpenRouter
key is read from `OPENROUTER_API_KEY`, `.env`, or
`~/.config/alan/openrouter.key` and is never printed.

Manual equivalent, if you want to see each step:

```bash
# 1. Create the app.
fly apps create alan-by-alchemist

# 2. Create the evidence volume, in the app's region. The mount in fly.toml
#    fails the deploy if this does not exist first.
fly volumes create alan_evidence -a alan-by-alchemist --region fra --size 1 --yes

# 3. Create a PostgreSQL cluster and attach it. Attach sets DATABASE_URL;
#    db_config.py resolves it for every module. 256 MB was too small for the
#    flex image (it crash-looped); 512 MB is the working floor.
fly postgres create --name alan-db --region fra \
  --initial-cluster-size 1 --vm-size shared-cpu-1x --vm-memory 512 \
  --volume-size 1 --autostart
fly postgres attach alan-db -a alan-by-alchemist

# 3b. Pin the database machine up. The flex image ships with auto-stop on and
#     stops after ~5 minutes, which kills live connections mid-run.
fly machine update "$(fly machine list -a alan-db --json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')" \
  -a alan-db --autostop=off --yes

# 4. Set the secrets. Use a generated judge key, not the repo's demo default.
fly secrets set \
  OPENROUTER_API_KEY='<openrouter-key>' \
  MSOE_API_KEYS="default:alan-judge-$(openssl rand -hex 16)" \
  MSOE_SYNTHETIC_SHARED_SECRET="$(openssl rand -hex 32)" \
  -a alan-by-alchemist

# 5. Build and deploy. --remote-only needs no local Docker daemon.
fly deploy -a alan-by-alchemist --remote-only

# 6. Seed the synthetic demo once. Additive and idempotent; safe to re-run.
fly ssh console -a alan-by-alchemist \
  -C "python scripts/seed_alan_demo.py --school-id default"
```

Open `https://alan-by-alchemist.fly.dev/app/plugin` and sign in with the key
from step 4.

### Why the hosted path needed a code change

`alan/ddl.py` understood `DATABASE_URL` while `main.py`, `sis_adapter.py`,
`audit_log.py`, `action_outbox.py` and a dozen others each kept a private
`PG_CONFIG` dict reading only `PG*`. A Fly deploy would have applied its schema
to the real database and then queried `localhost:5432` for every request. All
modules now import `db_config.PG_CONFIG`, which resolves `DATABASE_URL` first
and falls back to `PG*`, and `test_db_config.py` fails if any module
reintroduces a private copy. The container is the proof: it boots healthy with
`DATABASE_URL` set and no `PG*` variables.

### Inference provider

OpenRouter is the deployed provider. `fly.toml` sets
`MSOE_LLM_PROVIDER=openrouter` with a free default and fallback; the whole
catalogue is selectable through `OPENROUTER_MODEL`, so a judge can switch to a
stronger model. Spend is bounded with a credit limit on the OpenRouter key in
the dashboard — not by a code allowlist. A malformed model id still fails
before the network.

Before a release that touches the provider, run the opt-in live call once with
the key the deploy uses:

```bash
MSOE_OPENROUTER_LIVE=1 python3 -m pytest test_openrouter_contract.py -q
```

### Keep it alive (and inside the free allowance)

The app machine is 1 GB and suspends when nobody is connected; the same
settings resume it on the next request, so the first page load after an idle
period takes a few seconds. Postgres runs on a 512 MB machine and stays up
because a database cannot cold-start usefully behind a proxy; it is pinned with
`fly machine update --autostop=off` — the flex image's default stopped it every
five minutes and killed live connections mid-run. Keep
both alive through the Grand Finale on **6 May 2027** and watch the usage page;
if the app never suspends (platform health checks can keep it busy), remove the
`[[http_service.checks]]` block and alarm on `/health` externally instead.

### Neo4j

Neo4j is optional for the first hosted demo. Without it, the Python/SQL graph
fallback keeps the same Student to RiskFlag to Standard to Policy shape. If you
want the graph backend visible, create a Neo4j Aura instance and set:

```bash
fly secrets set \
  NEO4J_URI='bolt+s://...' \
  NEO4J_USER='neo4j' \
  NEO4J_PASSWORD='...' \
  -a alan-by-alchemist
```

### Test the hosted link

```bash
cd web
MSOE_API_URL=https://alan-by-alchemist.fly.dev \
MSOE_API_KEY="<judge-key-from-$HOME/.config/alan/judge-key>" \
npx playwright test e2e/agent-home.spec.ts e2e/plugin.spec.ts
```

Then put the URL and the judge credential into the portal, the deck and the
judge guide.

## What not to use

- **Netlify or Cloudflare Pages alone:** static hosting only. They cannot run
  the API or the worker.
- **Cloudflare Workers:** the app uses Python, psycopg2, native libraries and a
  long-running worker.
- **A temporary tunnel on a laptop:** useful for a remote screen test, not for
  a five-month judge link.
- **Render or Railway without a UAE region:** convenient for a synthetic demo,
  but disclose the host region and do not claim UAE residency when the host is
  outside the UAE. This demo does exactly that: `eu-central` + `synthetic-demo`.

## Security and honesty

The public demo uses synthetic data only. The current free inference provider
may use inputs for training, so do not put real student, parent or staff data
into the public link. Production intent is a strict zero data retention
provider, a DPA, UAE residency and the same PII scrub and approval gate. Do not
claim ZDR until it is contracted and configured.

The judge key is a synthetic convenience credential, not a production secret.
It is generated per deployment, kept outside the repository, and can be rotated
with `fly secrets set MSOE_API_KEYS="default:<new-key>"`; rotate it if the link
is public for months. The rate limit and the request budget stay in place.

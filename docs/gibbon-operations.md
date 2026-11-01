# Gibbon operational sync (Phase G5)

`scripts/gibbon/sync_loop.py` keeps MSOE current without a manual bridge run.
It performs one cycle at a time:

1. pulls the Gibbon increment (`gibbon_bridge.sync_all`) and ingests it;
2. records `last_success_at`, `last_error`, per-entity row counts, the
   connector watermark and the failure count in `connector_state`;
3. retries `FAILED` outbox rows whose backoff is due.

## Running

```bash
make sync     # one cycle inside the msoe_sync sidecar
make demo     # bring the stack up, wait for the API, run one cycle
```

The `msoe_sync` compose service runs the same loop with
`--interval 300` (5 minutes). The API does not depend on it; both share
`connector_state`, so `GET /api/v1/sis/status` is correct after a restart.

One-shot forms:

```bash
podman exec msoe_sync python scripts/gibbon/sync_loop.py --once
podman exec msoe_sync python scripts/gibbon/sync_loop.py --once --full
podman exec msoe_sync python scripts/gibbon/sync_loop.py --reset-dead-letter
```

## Backoff and dead letters

A failed sync increments `sync.failures` and schedules the next attempt with
exponential backoff: `base * 2^(n-1)`, capped at `max`. Defaults are 15s base,
300s cap, 6 attempts. At the limit the loop writes `sync.dead_letter` and stops
pulling; it keeps retrying due outbox rows. It does **not** reset itself — fix
the source/credentials, then run `--reset-dead-letter`.

| Variable | Default | Meaning |
|---|---|---|
| `MSOE_SYNC_INTERVAL_S` | 300 | idle poll interval |
| `MSOE_SYNC_MAX_FAILURES` | 6 | failures before dead letter |
| `MSOE_SYNC_BASE_DELAY_S` | 15 | first retry delay |
| `MSOE_SYNC_MAX_DELAY_S` | 300 | backoff cap |

## Status contract

`GET /api/v1/sis/status` now carries a top-level `sync` object:

```json
{
  "connector": "gibbon",
  "school_id": "default",
  "last_success_at": "2026-11-01T08:00:00Z",
  "last_error": null,
  "rows_in_last_sync": {"students": 414, "staff": 47},
  "watermark": "2026-11-01T07:59:00",
  "failures": 0,
  "dead_letter": null
}
```

The operations dashboard shows the sync state, last success time, row total,
watermark, failure count and last error / dead letter.

## Outbox retries

`action_outbox` rows gained `next_attempt_at` and `dead_letter`. A failed write
is scheduled with the same exponential rule (defaults 5 attempts, 60s base,
1h cap). The sync loop claims rows where `next_attempt_at <= NOW()` and
`dead_letter = FALSE`, then re-dispatches the stored approval action.

- `GET /api/v1/outbox?status=FAILED` lists failures including fields.
- `POST /api/v1/outbox/{id}/retry` retries one row explicitly; this re-arms a
  dead-letter row for inspection or after a fix.
- Rows created before G5 have `next_attempt_at = NULL` and are not
  auto-retried; use the explicit retry endpoint for those.

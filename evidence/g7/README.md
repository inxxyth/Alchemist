# G7 evidence bundle — Grand Final hardening (M7)

Captured on **2026-11-10** from the running Podman stack on the synthetic,
offline demo profile. Everything here is produced by a command in this file;
none of it is hand-written.

```bash
make offline        # synthetic host, MSOE_LLM_EXTERNAL=off, stack up
make test           # 211 tests on the default stack
make e2e-agent      # agent trace + refusal + approval/curfew hold
make e2e-sinker     # split-screen + drift 409 + recovery
bash scripts/coldstart_bench.sh   # 20 measured cold-start agent runs
```

## Split-screen portal capture (M7.1–M7.2)

`web/e2e/sinker-demo.spec.ts` (green, `playwright-sinker.log`) runs the real
agent goal

> `Fill the ADEK eSIS attendance excusal form in the portal for the top Grade 7 case.`

through the offline deterministic loop, which stages
`UPDATE_ATTENDANCE_EXCUSED` (`ACT-09464`). The page then:

1. shows the staged approval on the left and the reviewed ADEK eSIS mock
   form on the right, filling 6/6 fields in fixture order;
2. keeps **Save disabled** (`save_clicked: FALSE`, zero outbox rows);
3. approves the action through the real approval path;
4. applies the `remove-field` demo drift → the preview reports
   `minutes_present` unresolved;
5. executes → **`409 DOM_PARITY_MISMATCH`**, `save_clicked: FALSE`, one
   FAILED outbox row for `sinker:ACT-09464:adek_esis`, and one
   `side_effect/FAILED` audit entry — no evidence file;
6. removes the drift → executes again → **`VERIFIED`** read-back on the same
   approved action (one SUCCEEDED outbox row; replay is idempotent).

Screenshots: `sinker.png` (split-screen, all 6 fields filled, Save
disabled), `sinker-drift-409.png` (the refusal) and `sinker-recovery.png`
(the verified retry). Machine-readable: `sinker-result.json`. The committed fixture is
never mutated — the drift is an in-memory copy at the execute seam.

## Agent acceptance run (M7.3 context)

`web/e2e/agent-demo.spec.ts` (historical M7 run; the spec and Agent tab were
removed in v3, current gate: `agent-home.spec.ts`) proved the hero trace, the visible
`REFUSED / NO_EVIDENCE` banner, and — because this session ran inside the
enforced **20:00–07:00 GST** quiet hours — the curfew branch: Approve returns
the documented hold, the approval stays `PENDING_HUMAN_APPROVAL`, no
`side_effect/EXECUTED` exists, and the `approval_decision/BLOCKED` audit
entry is present. See `agent-curfew-blocked.json` and
`playwright-agent-curfew.log`.

The in-window executed-write capture (`approval_decision/APPROVED` +
`side_effect/EXECUTED`) is the committed M4 evidence in `evidence/g6/`.
The E2E asserts whichever branch the server reports, so it is green at any
hour without weakening the assertion.

## Offline / hotspot mode (M7.3)

`offline-health.json` is the live `/health` block:

- `offline.active = true`, `egress = []`
- `components.inference = local`, `host = synthetic`, `graph = neo4j`
- `llm.external_allowed = false`, provider `deterministic`
- `residency.allowed = true` (`uae-north`)

`test_offline_mode.py` is the egress proof: an agent run and a sinker preview
succeed with `urllib.request.urlopen` and the LLM client's network methods
booby-trapped. It also forces Neo4j down and asserts `/health` reports the
Python/SQL fallback (`offline.components.graph = "python fallback"`).

## Cold-start proof (M7.4)

`scripts/coldstart_bench.sh` stops the stack, starts it from stopped, waits
for `/health`, then times 20 read-only roster goals
(`How many active students are in Grade 7?`):

| Measurement | Value |
|---|---:|
| Stack stop | 10.9 s |
| **Stack ready from stopped** | **26.6 s** (Podman/Postgres/Neo4j boot; reported separately) |
| Request min / median / max | **52.9 / 56.7 / 81.7 ms** |
| Target | 2,000 ms per request — all 20 within target |
| LLM calls | 0 |
| Run status | `SUCCEEDED` × 20, read-only (no approval staged) |

`coldstart.json` + `coldstart.log` hold the full per-run table. The script
runs with `MSOE_LLM_EXTERNAL=off`, refuses to report unless
`/health.offline.active` is true, and records that **Wi-Fi-off cannot be
enforced from inside the harness**. The physical Wi-Fi-off run is a human
step:

> Turn Wi-Fi off, run `bash scripts/coldstart_bench.sh`, and record the same
> numbers.

No number in this bundle was adjusted or estimated.

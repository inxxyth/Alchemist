# Baseline — recorded before Alan Day 1

**Recorded:** 2026-11-13, on branch `alan-v1` cut from the closed `grading-v1`.
**Purpose:** prove the tree is green before Alan work starts, so any later red
suite is attributable to Alan, not to pre-existing breakage.

If you re-run this on Day 1 and any line differs, stop and report. Do not "fix"
an unrelated failure to make the gate pass.

---

## Environment

| Item | Value |
|---|---|
| Runtime | Python 3.14.8 |
| Containers | podman + podman-compose |
| Stack | `msoe_postgres`, `msoe_neo4j`, `mailhog`, `msoe_api` — all healthy |
| Graph backend | Neo4j connected (`graph.backend=neo4j`, mode `auto`) |
| Data region | `uae-north`, residency allowed |
| Inference | offline active (`MSOE_LLM_EXTERNAL=off`) |
| Node | web dependencies installed |

`/health` at start:

```json
{"status":"healthy","postgres":"connected","neo4j":"connected",
 "graph":{"backend":"neo4j","connected":true,"mode":"auto"},
 "data_region":"uae-north","offline":{"active":true}}
```

**Known quirk:** `make demo-fast` ends with `timeout 180 podman wait
--condition=healthy msoe_api` which printed `-1` (the wait helper did not report
a zero code). `/health` and `podman ps` both reported `healthy` immediately
after. Recorded so Day 1 does not chase a false failure. If the API is not
healthy, that is a real stop condition.

---

## Commands and results

### `make demo-fast`

Exit 0. Stack started, all four containers healthy, `/health` green.

### `make test`

Exit **0**. Log: `/tmp/alan-baseline-make-test.log` (ephemeral).

| Segment | Result |
|---|---|
| Host unittest scripts (`test_synthetic_dataset`, `test_gibbon_mapping`, `test_gibbon_sso`, `test_host_adapter`, `test_approval_preflight`, `test_query_scope`, `test_security`) | 7 × `OK` |
| pytest group 1 (`test_dom_sinker`, `test_policy_pack`, `test_rubric_engine`) | **37 passed** |
| pytest group 2 (`test_agent_policy`, `test_agent_tools`, `test_agent_run`, `test_graph_fallback`, `test_offline_mode`, `test_clinic`, `test_grading_engine`) | **104 passed** |
| pytest group 3 (`test_attendance_comms`, `test_attendance_api`) | **38 passed** |
| Live API smoke (`test_api.py` inside `msoe_api`) | **14/14 passed** |

**Total pytest: 179 passed. Live API: 14/14. Zero failures.**

### `make test-full`

Exit **0**. Log: `/tmp/alan-baseline-test-full.log` (ephemeral).

Adds the Gibbon profile and restores the synthetic demo stack afterwards:

| Segment | Result |
|---|---|
| `test_gibbon_writeback.py` | **10 tests, OK** |
| `test_sync_operational.py` | **5 tests, OK** |

The default matrix ran again inside this target and stayed green.

### Web

```bash
npm --prefix web test          # 6 files, 45 tests passed
npm --prefix web run build     # tsc --noEmit + vite build, pass
```

### Collection

```bash
python3 -m pytest --collect-only -q | tail -1
# 362 tests collected
```

### Repository hygiene

```bash
git diff --check               # clean
git status --porcelain         # empty at baseline start
make opencode-check            # JSON valid, 9 agents, 7 commands
```

---

## What this baseline does **not** cover

- No real student, parent or staff data was used; fixtures and synthetic seeds only.
- No external provider was contacted: Composio/Gmail, Meta WhatsApp, Gemini or
  any other cloud key. Offline mode was active.
- No browser E2E (Playwright) run in this pass. Day 1's plugin gate adds its own
  route check; the existing E2E specs remain available via their `make` targets.
- Portal snapshots are the committed synthetic fixtures, not live captures.

---

## Day 1 instruction

Re-run at minimum:

```bash
make demo-fast
make test
npm --prefix web test
npm --prefix web run build
python3 -m pytest --collect-only -q | tail -1
git diff --check
```

If all match this record, the baseline gate is PASS. If not, stop and report the
exact diff before writing Alan code.

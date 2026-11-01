#!/usr/bin/env bash
set -Eeuo pipefail

# Deterministic validation gate for Alchemist + Gibbon (Phase G0+)
echo "[validate] 1/5 Python syntax check..."
python3 -m py_compile \
  main.py sis_adapter.py gibbon_bridge.py \
  gibbon_bootstrap_settings.py gibbon_install_msoe_module.py \
  gibbon_seed_demo_ops.py probe_dashboard.py test_api.py

echo "[validate] 2/5 Verify 5 running & healthy containers..."
for c in msoe_postgres msoe_neo4j msoe_api gibbon_db gibbon_app; do
  st="$(podman inspect --format '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$c" 2>/dev/null || echo 'missing')"
  if [[ "$st" != "running/healthy" && "$st" != "running/none" ]]; then
    echo "FAIL: container $c status is $st (expected running/healthy)" >&2
    exit 1
  fi
done
timeout 15 podman exec msoe_postgres pg_isready -U msoe_admin -d msoe_db >/dev/null
timeout 15 podman exec msoe_api python -c "import json, urllib.request; h=json.loads(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).read()); assert h.get('status')=='healthy' and h.get('postgres')=='connected' and h.get('neo4j')=='connected', h"
curl -fsS --max-time 10 http://127.0.0.1:8080/login.php >/dev/null

echo "[validate] 3/5 Probe Gibbon login + MSOE Dashboard module..."
probe_out="$(timeout 60 podman exec msoe_api python probe_dashboard.py)"
echo "$probe_out"
echo "$probe_out" | grep -q "LOGIN FAILED? False"
echo "$probe_out" | grep -q "HOME has MSOE Dashboard menu? True"
echo "$probe_out" | grep -q "DASHBOARD HTTP 200"
echo "$probe_out" | grep -q "access denied? False"

echo "[validate] 4/5 Run Gibbon -> MSOE bridge..."
bridge_out="$(timeout 60 podman exec msoe_api python gibbon_bridge.py --full)"
echo "$bridge_out" | python3 -c "
import json, sys
d = json.load(sys.stdin)
sync = d.get('rows_in_last_sync', {})
assert not d.get('connector_errors'), f'Unexpected connector_errors: {d}'
for k in ('students', 'staff', 'attendance', 'fees'):
    assert sync.get(k, 0) > 0, f'Expected {k} > 0 in {sync}'
print('[validate] Bridge counts OK:', sync)
"

echo "[validate] 5/5 Run MSOE API smoke test suite (9/9)..."
timeout 120 podman exec -e BASE=http://127.0.0.1:8000 msoe_api python -u test_api.py

echo "[validate] ALL GATES GREEN"

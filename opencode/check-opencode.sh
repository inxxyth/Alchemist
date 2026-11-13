#!/usr/bin/env bash
# Validate the canonical OpenCode setup and detect sync drift.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAIL=0
fail() { printf 'FAIL: %s\n' "$*" >&2; FAIL=1; }
ok() { printf 'ok: %s\n' "$*"; }

# 1. JSON config is valid JSON.
if [[ -f "$ROOT/opencode.json" ]]; then
  if python -m json.tool "$ROOT/opencode.json" >/dev/null 2>&1; then
    ok "opencode.json is valid JSON"
  else
    fail "opencode.json is not valid JSON"
  fi
else
  fail "opencode.json is missing"
fi

# 2. Frontmatter and V2 field checks.
if ! python - "$ROOT" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
agents = sorted((root / "opencode" / "agent").glob("*.md"))
commands = sorted((root / "opencode" / "commands").glob("*.md"))

try:
    import yaml
except Exception:
    yaml = None

def frontmatter(path: Path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None, "missing opening frontmatter"
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, "missing closing frontmatter"
    raw = text[4:end]
    if yaml is None:
        return {}, None
    try:
        data = yaml.safe_load(raw) or {}
    except Exception as exc:
        return None, f"invalid YAML: {exc}"
    if not isinstance(data, dict):
        return None, "frontmatter is not a mapping"
    return data, None

bad = 0
for path in agents:
    if path.name == "README.md":
        continue
    data, error = frontmatter(path)
    if error:
        print(f"FAIL: {path}: {error}"); bad += 1; continue
    if data is None:
        continue
    if not data.get("description"):
        print(f"FAIL: {path}: missing description"); bad += 1
    if data.get("mode") not in {"primary", "subagent", "all"}:
        print(f"FAIL: {path}: mode must be primary|subagent|all"); bad += 1
    for legacy in ("permission", "tools", "maxSteps", "disable", "prompt"):
        if legacy in data:
            print(f"FAIL: {path}: legacy V1 field {legacy!r}"); bad += 1

for path in commands:
    if path.name == "README.md":
        continue
    data, error = frontmatter(path)
    if error:
        print(f"FAIL: {path}: {error}"); bad += 1; continue
    if data and not data.get("description"):
        print(f"FAIL: {path}: missing description"); bad += 1

if bad:
    raise SystemExit(1)
print(f"ok: {len([p for p in agents if p.name != 'README.md'])} agent frontmatter(s)")
print(f"ok: {len([p for p in commands if p.name != 'README.md'])} command frontmatter(s)")
PY
then
  FAIL=1
fi

# 3. Canonical files are present and synced.
check_pair() {
  local src="$1" dst="$2"
  if [[ ! -f "$src" ]]; then fail "missing canonical file: $src"; return; fi
  if [[ ! -f "$dst" ]]; then fail "missing synced file: $dst (run make opencode-sync)"; return; fi
  if ! cmp -s "$src" "$dst"; then
    fail "drift: $dst differs from $src (run make opencode-sync)"
  fi
}

while IFS= read -r -d '' file; do
  check_pair "$file" "$ROOT/.opencode/agents/$(basename "$file")"
done < <(find "$ROOT/opencode/agent" -maxdepth 1 -type f -name '*.md' ! -name 'README.md' -print0)

while IFS= read -r -d '' file; do
  check_pair "$file" "$ROOT/.opencode/commands/$(basename "$file")"
done < <(find "$ROOT/opencode/commands" -maxdepth 1 -type f -name '*.md' ! -name 'README.md' -print0)

# 4. Required entry points.
[[ -f "$ROOT/AGENTS.md" ]] || fail "AGENTS.md is missing"
[[ -f "$ROOT/opencode/opencode.md" ]] || fail "opencode/opencode.md is missing"
[[ -f "$ROOT/opencode/agent/README.md" ]] || fail "opencode/agent/README.md is missing"

if [[ "$FAIL" -ne 0 ]]; then
  printf '\nOpenCode check failed.\n' >&2
  exit 1
fi
printf '\nOpenCode check passed.\n'

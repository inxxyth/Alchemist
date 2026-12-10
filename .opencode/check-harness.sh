#!/usr/bin/env bash
# Validate the lean OpenCode harness (.opencode/ is canonical; no sync step).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
FAIL=0
fail() { printf 'FAIL: %s\n' "$*" >&2; FAIL=1; }
ok() { printf 'ok: %s\n' "$*"; }

# 1. Config is valid JSON and points at the one lead agent.
if python3 -m json.tool opencode.json >/dev/null 2>&1; then
  ok "opencode.json is valid JSON"
else
  fail "opencode.json is not valid JSON"
fi
grep -q '"default_agent": "aios-lead"' opencode.json \
  && ok "default_agent is aios-lead" \
  || fail "default_agent is not aios-lead"
grep -q '"model": "opencode-go/muse-ember-1.1-free"' opencode.json \
  && ok "default model is opencode-go/muse-ember-1.1-free" \
  || fail "default model is not opencode-go/muse-ember-1.1-free"

# 2. Required files exist; retired harness paths stay gone.
for f in AGENTS.md opencode.json .opencode/agents/aios-lead.md; do
  [[ -f "$f" ]] || fail "missing: $f"
done
for gone in opencode .claude/agents .claude/system-prompts; do
  [[ ! -e "$gone" ]] || fail "retired harness path still present: $gone"
done
[[ -f opencode/opencode.md ]] && fail "retired opencode/opencode.md still present"
[[ "$FAIL" -eq 0 ]] && ok "required files present, retired paths gone"

# 3. Exactly one primary agent; every agent/command has V2 frontmatter.
python3 - <<'PY'
import sys
from pathlib import Path

try:
    import yaml
except Exception:
    yaml = None

def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None, "missing opening frontmatter"
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, "missing closing frontmatter"
    if yaml is None:
        return {}, None
    try:
        data = yaml.safe_load(text[4:end]) or {}
    except Exception as exc:
        return None, f"invalid YAML: {exc}"
    if not isinstance(data, dict):
        return None, "frontmatter is not a mapping"
    return data, None

bad = 0
agents = sorted(Path(".opencode/agents").glob("*.md"))
for path in agents:
    data, err = frontmatter(path)
    if err:
        print(f"FAIL: {path}: {err}"); bad += 1; continue
    if not data.get("description"):
        print(f"FAIL: {path}: missing description"); bad += 1
    if data.get("mode") not in {"primary", "subagent", "all"}:
        print(f"FAIL: {path}: mode must be primary|subagent|all"); bad += 1
    for legacy in ("permission", "tools", "maxSteps", "disable", "prompt"):
        if legacy in data:
            print(f"FAIL: {path}: legacy V1 field {legacy!r}"); bad += 1
primaries = [p for p in agents if p.name == "aios-lead.md"]
if len(primaries) != 1:
    print("FAIL: expected exactly one agent file (aios-lead.md)"); bad += 1

for path in sorted(Path(".opencode/commands").glob("*.md")):
    data, err = frontmatter(path)
    if err:
        print(f"FAIL: {path}: {err}"); bad += 1; continue
    if data and not data.get("description"):
        print(f"FAIL: {path}: missing description"); bad += 1

if bad:
    sys.exit(1)
print(f"ok: {len(agents)} agent(s), frontmatter valid")
PY
[[ $? -eq 0 ]] || FAIL=1

# 4. No stale references to the retired harness in live config/docs entry points.
if grep -nE 'alan-(lead|domain|explorer|connectors|knowledge|ui|reviewer|qa|docs)|(^|[^.])opencode/(agent/|commands/|templates/)|make opencode-' \
     opencode.json AGENTS.md .opencode/agents/aios-lead.md Makefile >/dev/null 2>&1; then
  fail "stale retired-harness reference in opencode.json/AGENTS.md/agent/Makefile"
else
  ok "no stale retired-harness references"
fi

if [[ "$FAIL" -ne 0 ]]; then
  printf '\nHarness check FAILED.\n' >&2
  exit 1
fi
printf '\nHarness check passed.\n'

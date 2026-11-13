#!/usr/bin/env bash
# Sync canonical OpenCode definitions into the folders OpenCode discovers.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_AGENTS="$ROOT/opencode/agent"
SRC_COMMANDS="$ROOT/opencode/commands"
DST_AGENTS="$ROOT/.opencode/agents"
DST_COMMANDS="$ROOT/.opencode/commands"

mkdir -p "$DST_AGENTS" "$DST_COMMANDS"

# Remove only the files this script owns. Do not touch unrelated .opencode files.
find "$DST_AGENTS" -maxdepth 1 -type f -name '*.md' -delete
find "$DST_COMMANDS" -maxdepth 1 -type f -name '*.md' -delete

synced_agents=0
while IFS= read -r -d '' file; do
  cp "$file" "$DST_AGENTS/$(basename "$file")"
  synced_agents=$((synced_agents + 1))
done < <(find "$SRC_AGENTS" -maxdepth 1 -type f -name '*.md' ! -name 'README.md' -print0)

synced_commands=0
while IFS= read -r -d '' file; do
  cp "$file" "$DST_COMMANDS/$(basename "$file")"
  synced_commands=$((synced_commands + 1))
done < <(find "$SRC_COMMANDS" -maxdepth 1 -type f -name '*.md' ! -name 'README.md' -print0)

printf 'Synced %d agent(s) -> %s\n' "$synced_agents" "$DST_AGENTS"
printf 'Synced %d command(s) -> %s\n' "$synced_commands" "$DST_COMMANDS"

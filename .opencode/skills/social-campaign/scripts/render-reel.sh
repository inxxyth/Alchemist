#!/usr/bin/env bash
# Render the Veylora Instagram Reel.
# Works from a project-local skill copy (.opencode/skills/...) or the global
# copy (~/.config/opencode/skills/...), from any working directory.
# Resolution order for the reel project:
#   1. $VEYLORA_REEL_DIR
#   2. ./social/reel or an ancestor's social/reel (walk up from $PWD)
#   3. canonical install: /home/inxxyth/Desktop/Alchemist/social/reel
#   4. script-relative repo root (project-local layout only)
# Usage: bash render-reel.sh [props.json]
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

resolve_reel_dir() {
  local candidate
  if [[ -n "${VEYLORA_REEL_DIR:-}" ]]; then
    candidate="$VEYLORA_REEL_DIR"
    [[ -d "$candidate" ]] && { printf '%s' "$candidate"; return 0; }
  fi
  local dir="$PWD"
  for _ in 1 2 3 4 5 6; do
    candidate="$dir/social/reel"
    [[ -d "$candidate" ]] && { printf '%s' "$candidate"; return 0; }
    dir="$(dirname "$dir")"
  done
  candidate="/home/inxxyth/Desktop/Alchemist/social/reel"
  [[ -d "$candidate" ]] && { printf '%s' "$candidate"; return 0; }
  candidate="$(cd "$SCRIPT_DIR/../../../.." 2>/dev/null && pwd)/social/reel"
  [[ -d "$candidate" ]] && { printf '%s' "$candidate"; return 0; }
  return 1
}

REEL_DIR="$(resolve_reel_dir)" || {
  echo "could not locate the Veylora reel project." >&2
  echo "Set VEYLORA_REEL_DIR=/path/to/social/reel or run from the Alchemist repo." >&2
  exit 1
}

PROPS="${1:-$REEL_DIR/props.json}"
OUT="$REEL_DIR/out/veylora-reel.mp4"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found on PATH" >&2; exit 1; }
[[ -f "$PROPS" ]] || { echo "missing props file: $PROPS (copy props.example.json)" >&2; exit 1; }

cd "$REEL_DIR"
[[ -d node_modules ]] || npm install --no-audit --no-fund

timeout 900 npx remotion render src/index.ts VeyloraReel "$OUT" --props="$PROPS" \
  2>&1 | tail -n 12

ffprobe -v error -show_entries format=duration,size \
  -show_entries stream=width,height,codec_name -of default=noprint_wrappers=1 "$OUT"

echo "rendered: $OUT (reel dir: $REEL_DIR)"

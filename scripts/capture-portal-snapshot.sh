#!/usr/bin/env bash
# M7.6 — staff-run, human-reviewed portal snapshot capture.
#
# The sinker verifies against versioned HTML in fixtures/portals/*.html.
# When ADEK eSIS / PASS / MoE rename or move a field, a staff member runs
# this script on their own machine, logs into the real portal with their own
# credentials, opens the blank form, and captures the page HTML.
#
# It NEVER runs in CI or on stage, NEVER stores credentials, and NEVER
# overwrites the tracked fixture. The capture lands in fixtures/portals/
# review/ (gitignored) so a human can:
#   1. confirm there is no student data in it,
#   2. confirm the selector profile still resolves,
#   3. copy it over fixtures/portals/<target>.html and bump PROFILE_VERSION
#      in integrations/dom_sinker/mapper.py,
#   4. re-run `python3 -m pytest -q test_dom_sinker.py`.
#
# Usage:
#   bash scripts/capture-portal-snapshot.sh --portal adek_esis --url https://...
#   bash scripts/capture-portal-snapshot.sh --portal adek_esis --dry-run
#
# If the portal blocks capture (SSO/MFA), save the page manually and strip it
# by hand — same review rule. Do not drive the live portal in a demo.
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORTALS=(adek_esis adek_pass moe_spea_portal phoenix_rise)
OUT_DIR="fixtures/portals/review"
PORTAL=""
URL=""
DRY_RUN=0

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
}

die() { echo "REFUSED: $*" >&2; exit 2; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --portal) PORTAL="${2:-}"; shift 2 ;;
    --url) URL="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument '$1' (see --help)" ;;
  esac
done

[ -n "$PORTAL" ] || die "--portal is required (one of: ${PORTALS[*]})"
case " ${PORTALS[*]} " in
  *" $PORTAL "*) ;;
  *) die "unknown portal '$PORTAL' (known: ${PORTALS[*]})" ;;
esac

# Never in CI, never on stage.
[ -z "${CI:-}" ] || die "refusing to run in CI (this script is staff-run only)"
[ -z "${MSOE_STAGE:-}" ] || die "refusing to run on stage (capture in rehearsal only)"

TRACKED="fixtures/portals/$PORTAL.html"
[ -f "$TRACKED" ] || die "tracked fixture '$TRACKED' is missing"

checklist() {
  cat <<TXT

--- review checklist (human, before committing) -----------------------------
 [ ] The captured HTML contains no student data: no names, EIDs, phones,
     emails, addresses, or record IDs from the real portal.
 [ ] The selector profile still resolves for a synthetic payload (above).
 [ ] Copy the reviewed file over '$TRACKED'
     and bump PROFILE_VERSION in integrations/dom_sinker/mapper.py.
 [ ] Re-run: python3 -m pytest -q test_dom_sinker.py
 [ ] Commit the fixture + the version bump together, and say what changed
     in the portal (renamed field, new page, etc.).
 [ ] Never commit 'fixtures/portals/review/' and never store credentials.
---------------------------------------------------------------------------
TXT
}

# ---- dry run: no browser, no network, nothing written to the repo ----------
if [ "$DRY_RUN" -eq 1 ]; then
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  cp "$TRACKED" "$TMP/$PORTAL.html"

  python3 - "$TMP/$PORTAL.html" "$PORTAL" <<'PY'
import json
import sys

from integrations.dom_sinker.mapper import resolve_form_fields

path, portal = sys.argv[1], sys.argv[2]
html = open(path, encoding="utf-8").read()
payload = {
    "student_id": "S-1",
    "source_student_id": "S-1",
    "grade_level": 7,
    "attendance_date": "2026-09-11",
    "status": "absent",
    "minutes_present": 0,
}
resolved = resolve_form_fields(html, portal, payload)
resolved_count = len(resolved["fields"])
total = resolved_count + len(resolved["unresolved"])
print(f"DRY RUN: {resolved_count}/{total} fields resolve against "
      f"{path} (profile v{resolved['profile_version']})")
if resolved["unresolved"]:
    print("UNRESOLVED: " + ", ".join(resolved["unresolved"]))
    raise SystemExit(1)
if total == 0:
    raise SystemExit("no fields resolved — the selector profile is empty")
json.dumps(resolved)  # the shape must stay JSON-serialisable
PY

  echo "DRY RUN: diff against the tracked fixture (expected: empty)"
  diff -u "$TRACKED" "$TMP/$PORTAL.html" || true
  echo "DRY RUN: nothing was written; no browser, no network."
  checklist
  exit 0
fi

# ---- real capture: staff login in a headed browser ------------------------
[ -n "$URL" ] || die "--url is required for a real capture (the portal login page)"
[ -d web/node_modules ] || die "web/node_modules is missing — run 'npm --prefix web install'"
mkdir -p "$OUT_DIR"
CAPTURED="$OUT_DIR/$PORTAL.html"

node scripts/capture_portal_snapshot.mjs --url "$URL" --out "$CAPTURED"

# PII safety net. Never print the matched values — only counts and labels.
if ! python3 - "$CAPTURED" <<'PY'
import re
import sys

html = open(sys.argv[1], encoding="utf-8").read()
patterns = {
    "Emirates ID (784-…)": r"\b784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d\b",
    "UAE phone (+9715… / 05…)": r"(?:\+?971[\s-]?5\d[\s-]?\d{3}[\s-]?\d{4}|\b05\d{8}\b)",
    "email address": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
}
found = False
for label, pattern in patterns.items():
    count = len(re.findall(pattern, html))
    if count:
        found = True
        print(f"PII WARNING: {count} match(es) for {label}")
if found:
    print("Do NOT commit this capture. Strip the identifiers, re-check, "
          "and only then copy it over the tracked fixture.")
    raise SystemExit(1)
print("PII scan: none of the known identifier shapes matched — still review "
      "the file by hand (names and free text are not detectable).")
PY
then
  echo "REFUSED: the capture looks like it contains student data." >&2
  echo "         It was saved to '$CAPTURED' (gitignored) for you to strip." >&2
  exit 4
fi

echo "--- diff: tracked fixture vs capture (human review) -----------------"
diff -u "$TRACKED" "$CAPTURED" || true
checklist

#!/usr/bin/env bash
# Deploy the judge prototype to Fly.io in Dubai (dxb).
#
# Idempotent: safe to run again after a failure. Everything that already exists
# is detected and left alone; only the missing piece is created.
#
#   ./scripts/deploy_fly.sh --check     # preflight only, changes nothing
#   ./scripts/deploy_fly.sh             # create, deploy, seed, smoke test
#
# Requires:
#   - flyctl, authenticated (`fly auth login`)
#   - an OpenRouter key: OPENROUTER_API_KEY, or in .env, or at
#     ~/.config/alan/openrouter.key
#
# The judge credential is generated once and reused. It is printed at the end
# because it is the thing that goes into the portal and the judge guide.

set -euo pipefail

cd "$(dirname "$0")/.."

APP="${FLY_APP:-$(awk -F'"' '/^app = / {print $2}' fly.toml)}"
REGION="${FLY_REGION:-$(awk -F'"' '/^primary_region = / {print $2}' fly.toml)}"
DB_APP="${FLY_DB_APP:-alan-db}"
VOLUME="${FLY_VOLUME:-alan_evidence}"
STATE_DIR="${ALAN_STATE_DIR:-$HOME/.config/alan}"
JUDGE_KEY_FILE="$STATE_DIR/judge-key"
OPENROUTER_KEY_FILE="$STATE_DIR/openrouter.key"
CHECK_ONLY=0

for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

FLY="${FLYCTL:-$(command -v flyctl || echo "$HOME/.fly/bin/flyctl")}"
say() { printf '\n== %s\n' "$*"; }
fail() { printf '\n!! %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- preflight
say "preflight"
[ -x "$FLY" ] || fail "flyctl not found. Install: curl -sL https://fly.io/install.sh | sh"
"$FLY" auth whoami >/dev/null 2>&1 || fail "not signed in. Run: fly auth login"
[ -n "$APP" ] || fail "no app name in fly.toml"
[ -n "$REGION" ] || fail "no primary_region in fly.toml"

if [ -n "${OPENROUTER_API_KEY:-}" ]; then
  MODEL_KEY="$OPENROUTER_API_KEY"
elif [ -f "$OPENROUTER_KEY_FILE" ]; then
  MODEL_KEY="$(tr -d '\n' < "$OPENROUTER_KEY_FILE")"
elif [ -f .env ] && grep -q '^OPENROUTER_API_KEY=.' .env; then
  MODEL_KEY="$(sed -n 's/^OPENROUTER_API_KEY=//p' .env | head -1 | tr -d '"' | tr -d "'" | tr -d '\r')"
else
  fail "no OpenRouter key. Export OPENROUTER_API_KEY or write it to $OPENROUTER_KEY_FILE"
fi
[ -n "$MODEL_KEY" ] || fail "the OpenRouter key is empty"

mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
if [ -s "$JUDGE_KEY_FILE" ]; then
  JUDGE_KEY="$(tr -d '\n' < "$JUDGE_KEY_FILE")"
else
  JUDGE_KEY="alan-judge-$(openssl rand -hex 16)"
  printf '%s' "$JUDGE_KEY" > "$JUDGE_KEY_FILE"
  chmod 600 "$JUDGE_KEY_FILE"
fi
SYNTHETIC_SECRET_FILE="$STATE_DIR/synthetic-shared-secret"
if [ -s "$SYNTHETIC_SECRET_FILE" ]; then
  SYNTHETIC_SECRET="$(tr -d '\n' < "$SYNTHETIC_SECRET_FILE")"
else
  SYNTHETIC_SECRET="$(openssl rand -hex 32)"
  printf '%s' "$SYNTHETIC_SECRET" > "$SYNTHETIC_SECRET_FILE"
  chmod 600 "$SYNTHETIC_SECRET_FILE"
fi

echo "app:        $APP ($REGION)"
echo "postgres:   $DB_APP"
echo "volume:     $VOLUME"
echo "judge key:  stored at $JUDGE_KEY_FILE"
echo "model key:  present"

if [ "$CHECK_ONLY" -eq 1 ]; then
  say "check complete — nothing changed"
  exit 0
fi

# -------------------------------------------------------------------- app
say "app"
if "$FLY" status -a "$APP" >/dev/null 2>&1; then
  echo "exists"
else
  "$FLY" apps create "$APP" || fail "could not create $APP"
fi

# ----------------------------------------------------------------- volume
# fly.toml mounts this at /app/evidence. A deploy fails if the volume is
# missing, so it has to exist before the first deploy.
say "volume"
if "$FLY" volumes list -a "$APP" 2>/dev/null | grep -qw "$VOLUME"; then
  echo "exists"
else
  "$FLY" volumes create "$VOLUME" -a "$APP" --region "$REGION" --size 1 --yes
fi

# --------------------------------------------------------------- postgres
say "postgres"
if "$FLY" secrets list -a "$APP" 2>/dev/null | grep -q 'DATABASE_URL'; then
  echo "already attached"
else
  if "$FLY" status -a "$DB_APP" >/dev/null 2>&1; then
    echo "$DB_APP exists, attaching"
  else
    "$FLY" postgres create --name "$DB_APP" --region "$REGION" \
      --initial-cluster-size 1 --vm-size shared-cpu-1x --vm-memory 512 \
      --volume-size 1 --autostart
  fi
  "$FLY" postgres attach "$DB_APP" -a "$APP"
  # The flex Postgres image arrives with auto-stop on. It stopped every five
  # minutes and killed live connections in the middle of a judge run, so the
  # demo database is pinned up.
  db_machine="$("$FLY" machine list -a "$DB_APP" --json \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')"
  "$FLY" machine update "$db_machine" -a "$DB_APP" --autostop=off --yes
fi

# ---------------------------------------------------------------- secrets
say "secrets"
# --stage so the three sets below apply together instead of restarting three
# times; the deploy that follows picks them up.
"$FLY" secrets set -a "$APP" --stage \
  OPENROUTER_API_KEY="$MODEL_KEY" \
  MSOE_API_KEYS="default:$JUDGE_KEY" \
  MSOE_SYNTHETIC_SHARED_SECRET="$SYNTHETIC_SECRET"
echo "staged"

# ----------------------------------------------------------------- deploy
say "deploy"
# --remote-only builds on Fly, so the local machine needs no Docker daemon.
"$FLY" deploy -a "$APP" --remote-only

# ------------------------------------------------------------ health wait
say "waiting for health"
URL="https://$APP.fly.dev"
for _ in $(seq 1 60); do
  if curl -fsS "$URL/health" >/dev/null 2>&1; then break; fi
  sleep 3
done
curl -fsS "$URL/health" >/dev/null || fail "health never came up at $URL/health"

# ------------------------------------------------------------------- seed
say "seed"
# Additive and idempotent: safe to re-run after a redeploy.
"$FLY" ssh console -a "$APP" -C \
  "python scripts/seed_alan_demo.py --school-id default"

# ------------------------------------------------------------------ smoke
say "smoke"
health="$(curl -fsS "$URL/health")"
printf '%s' "$health" | python3 -c '
import json, sys
body = json.load(sys.stdin)
assert body["postgres"] == "connected", body
llm = body.get("llm") or {}
print("health      ok, postgres connected, region", body.get("data_region"))
print("inference  ", llm.get("provider"), llm.get("model"))
assert llm.get("provider") == "openrouter", llm
'
printf 'spa         %s\n' "$(curl -s -o /dev/null -w '%{http_code}' "$URL/app/")"
printf 'auth        %s\n' "$(curl -s -o /dev/null -w '%{http_code}' \
  -H "X-API-Key: $JUDGE_KEY" "$URL/api/v1/me")"
printf 'governed    %s\n' "$(curl -s -o /dev/null -w '%{http_code}' \
  -H "X-API-Key: $JUDGE_KEY" "$URL/api/v1/agent/home")"

cat <<EOF

== live
Prototype:  $URL/app/plugin
Judge key:  $JUDGE_KEY

Next:
  1. Open $URL/app/plugin in a private window and sign in with the key above.
  2. Run the 2-minute script in submission/JUDGE_GUIDE.md, including the
     NO_EVIDENCE and SEND_REQUIRES_APPROVAL refusals.
  3. Put the URL and key in the portal, JUDGE_GUIDE.md, AGENT_CARD.md and the
     [Demo link] box on deck slide 13.
  4. Keep the app and database alive through 6 May 2027.
EOF

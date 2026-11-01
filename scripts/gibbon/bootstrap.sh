#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GIBBON_SHA="65f86bf061fa6e5d6d748b00df51b134a5b32cc0"

echo "[bootstrap] 1. Ensuring Gibbon v31 source at $GIBBON_SHA..."
if [[ ! -f "$ROOT_DIR/gibbon/gibbon.php" ]]; then
  if [[ -f "$ROOT_DIR/.gitmodules" ]]; then
    git -C "$ROOT_DIR" submodule update --init --depth 1 gibbon
  else
    git clone --depth 1 https://github.com/GibbonEdu/core.git "$ROOT_DIR/gibbon"
    git -C "$ROOT_DIR/gibbon" fetch --depth 1 origin "$GIBBON_SHA"
    git -C "$ROOT_DIR/gibbon" checkout "$GIBBON_SHA"
  fi
fi

echo "[bootstrap] 2. Writing gibbon/config.php from template..."
DB_HOST="${DB_HOST:-gibbon_db}" \
DB_USERNAME="${DB_USERNAME:-gibbon}" \
DB_PASSWORD="${DB_PASSWORD:-msoe_gibbon_2026}" \
DB_NAME="${DB_NAME:-gibbon}" \
GIBBON_GUID="${GIBBON_GUID:-msoe-gibbon-v31-local}" \
envsubst '${DB_HOST} ${DB_USERNAME} ${DB_PASSWORD} ${DB_NAME} ${GIBBON_GUID}' \
  < "$ROOT_DIR/scripts/gibbon/config.php.template" \
  > "$ROOT_DIR/gibbon/config.php"

echo "[bootstrap] 3. Running composer install inside gibbon_app..."
if [[ ! -f "$ROOT_DIR/gibbon/vendor/autoload.php" ]]; then
  if podman image exists composer:2; then
    podman run --rm -v "$ROOT_DIR/gibbon:/app:z" composer:2 \
      install --no-dev --no-interaction --ignore-platform-reqs --working-dir=/app
  else
    podman exec gibbon_app composer install --no-dev --no-interaction --ignore-platform-reqs --working-dir=/var/www/html
  fi
else
  echo "[bootstrap] vendor/autoload.php already present."
fi

echo "[bootstrap] 4. Ensuring MSOE Dashboard module files and writable uploads directory..."
mkdir -p "$ROOT_DIR/gibbon/uploads/cache/templates"
# Only the host-owned directories need changing here.  The container creates
# nested cache files under its rootless UID mapping; a recursive chmod walks
# those and fails with EPERM.
chmod a+rwx "$ROOT_DIR/gibbon/uploads" \
  "$ROOT_DIR/gibbon/uploads/cache" \
  "$ROOT_DIR/gibbon/uploads/cache/templates"
MODULE_DIR="$ROOT_DIR/gibbon/modules/MSOE Dashboard"
mkdir -p "$MODULE_DIR"
cp -f "$ROOT_DIR/scripts/gibbon/module/moduleFunctions.php" "$MODULE_DIR/moduleFunctions.php"
cp -f "$ROOT_DIR/scripts/gibbon/module/msoeDashboard.php" "$MODULE_DIR/msoeDashboard.php"
cp -f "$ROOT_DIR/scripts/gibbon/module/msoeDashboard.css" "$MODULE_DIR/msoeDashboard.css"
if [[ ! -f "$MODULE_DIR/msoeDashboard.php" || ! -f "$MODULE_DIR/moduleFunctions.php" || ! -f "$MODULE_DIR/msoeDashboard.css" ]]; then
  echo "ERROR: Missing $MODULE_DIR PHP/CSS files" >&2
  exit 1
fi

echo "[bootstrap] 5. Running DB settings, module installer, and demo ops seed..."
podman exec msoe_api python gibbon_bootstrap_settings.py
podman exec msoe_api python gibbon_install_msoe_module.py
podman exec msoe_api python gibbon_seed_demo_ops.py

echo "[bootstrap] Done."

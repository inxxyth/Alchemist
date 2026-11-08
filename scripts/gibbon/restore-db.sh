#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKUP_DIR="/tmp/opencode"
mkdir -p "$BACKUP_DIR"

echo "[restore-db] 1. Preserving live databases if containers exist..."
if podman container exists gibbon_db; then
  podman start gibbon_db >/dev/null 2>&1 || true
  for _ in {1..15}; do
    if podman exec gibbon_db mysqladmin ping -h127.0.0.1 -uroot -pmsoe_root_2026 >/dev/null 2>&1 || \
       podman exec gibbon_db mysqladmin ping -h127.0.0.1 -uroot -pmsoe_gibbon_root_2026 >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  if podman exec gibbon_db mysql -uroot -pmsoe_root_2026 -e 'SELECT 1' >/dev/null 2>&1; then
    podman exec gibbon_db mysqldump -uroot -pmsoe_root_2026 --databases gibbon \
      > "$BACKUP_DIR/gibbon_live_$(date +%Y%m%d).sql"
    echo "[restore-db] Backed up gibbon_db (legacy root pw) to $BACKUP_DIR"
  elif podman exec gibbon_db mysql -uroot -pmsoe_gibbon_root_2026 -e 'SELECT 1' >/dev/null 2>&1; then
    podman exec gibbon_db mysqldump -uroot -pmsoe_gibbon_root_2026 --databases gibbon \
      > "$BACKUP_DIR/gibbon_live_$(date +%Y%m%d).sql"
    echo "[restore-db] Backed up gibbon_db (compose root pw) to $BACKUP_DIR"
  fi
fi

if podman container exists msoe_postgres; then
  podman start msoe_postgres >/dev/null 2>&1 || true
  for _ in {1..15}; do
    if podman exec msoe_postgres pg_isready -U msoe_admin -d msoe_db >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  if podman exec msoe_postgres pg_isready -U msoe_admin -d msoe_db >/dev/null 2>&1; then
    podman exec msoe_postgres pg_dump -U msoe_admin -d msoe_db \
      > "$BACKUP_DIR/msoe_live_$(date +%Y%m%d).sql"
    echo "[restore-db] Backed up msoe_postgres to $BACKUP_DIR"
  fi
fi

echo "[restore-db] 2. Ensuring gibbon_db is running with compose configuration..."
if podman container exists gibbon_db; then
  mounts="$(podman inspect gibbon_db --format '{{json .Mounts}}')"
  if [[ "$mounts" != *"gibbon_db_data"* ]]; then
    echo "[restore-db] Replacing legacy anonymous-volume gibbon_db container with compose gibbon_db..."
    podman rm -f gibbon_db >/dev/null
    (cd "$ROOT_DIR" && podman compose up -d gibbon_db)
  fi
else
  (cd "$ROOT_DIR" && podman compose up -d gibbon_db)
fi

echo "[restore-db] 3. Waiting for gibbon_db health..."
for _ in {1..30}; do
  if podman exec gibbon_db mysql -h127.0.0.1 -uroot -pmsoe_gibbon_root_2026 -e 'SELECT 1' >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

table_count="$(podman exec gibbon_db mysql -N -B -uroot -pmsoe_gibbon_root_2026 gibbon -e 'SHOW TABLES;' 2>/dev/null | wc -l)"
student_count="$(podman exec gibbon_db mysql -N -B -uroot -pmsoe_gibbon_root_2026 gibbon -e 'SELECT COUNT(*) FROM gibbonStudentEnrolment;' 2>/dev/null || echo 0)"
if [[ "$table_count" -lt 200 || "$student_count" -eq 0 ]]; then
  echo "[restore-db] Loading gibbon.sql and gibbon_demo.sql into gibbon_db (tables=$table_count, students=$student_count)..."
  podman exec gibbon_db mysql -uroot -pmsoe_gibbon_root_2026 -e "DROP DATABASE IF EXISTS gibbon; CREATE DATABASE gibbon DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; GRANT ALL PRIVILEGES ON gibbon.* TO 'gibbon'@'%'; FLUSH PRIVILEGES;"
  podman exec -i gibbon_db mysql --init-command="SET SESSION sql_mode='';" -uroot -pmsoe_gibbon_root_2026 gibbon < "$ROOT_DIR/fixtures/gibbon/gibbon.sql"
  podman exec -i gibbon_db mysql --init-command="SET SESSION sql_mode='';" -uroot -pmsoe_gibbon_root_2026 gibbon < "$ROOT_DIR/fixtures/gibbon/gibbon_demo.sql"
else
  echo "[restore-db] gibbon_db already has $table_count tables and $student_count enrolments; skipping base SQL import."
fi

echo "[restore-db] Done."

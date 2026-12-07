#!/usr/bin/env bash
set -euo pipefail

# Automated MySQL backup script for GIRAS (safe for daily cron on VPS/Docker).
# Usage:
#   DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=giras_db DB_USER=giras DB_PASSWORD=secret ./scripts/backup_mysql.sh
# Or with Docker Compose:
#   DOCKER_CONTAINER=giras-db DB_NAME=giras_db DB_USER=giras DB_PASSWORD=secret ./scripts/backup_mysql.sh

BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DB_NAME="${DB_NAME:?DB_NAME is required}"
DB_USER="${DB_USER:?DB_USER is required}"
DB_PASSWORD="${DB_PASSWORD:?DB_PASSWORD is required}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DOCKER_CONTAINER="${DOCKER_CONTAINER:-}"

mkdir -p "${BACKUP_DIR}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.sql.gz"

echo "[backup] Starting backup of database '${DB_NAME}' -> ${OUT_FILE}"

if [ -n "${DOCKER_CONTAINER}" ]; then
  docker exec -e MYSQL_PWD="${DB_PASSWORD}" "${DOCKER_CONTAINER}" \
    mysqldump \
      --single-transaction \
      --quick \
      --routines \
      --triggers \
      --default-character-set=utf8mb4 \
      -u "${DB_USER}" \
      "${DB_NAME}" | gzip -9 > "${OUT_FILE}"
else
  MYSQL_PWD="${DB_PASSWORD}" mysqldump \
    --single-transaction \
    --quick \
    --routines \
    --triggers \
    --default-character-set=utf8mb4 \
    -h "${DB_HOST}" \
    -P "${DB_PORT}" \
    -u "${DB_USER}" \
    "${DB_NAME}" | gzip -9 > "${OUT_FILE}"
fi

FILESIZE="$(du -h "${OUT_FILE}" | cut -f1)"
echo "[backup] Backup complete (${FILESIZE}). Pruning backups older than ${RETENTION_DAYS} days..."

find "${BACKUP_DIR}" -type f -name "${DB_NAME}_*.sql.gz" -mtime +"${RETENTION_DAYS}" -delete
echo "[backup] Done."

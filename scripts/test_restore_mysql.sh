#!/usr/bin/env bash
set -euo pipefail

# Non-destructive MySQL backup restore verification script for GIRAS.
# Restores a .sql.gz dump into an isolated temporary database, verifies core
# schema tables and row counts, then drops the temporary database on exit.
# NEVER modifies the production database.
#
# Usage:
#   DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=giras_db DB_USER=giras DB_PASSWORD=secret \
#     ./scripts/test_restore_mysql.sh [path/to/backup.sql.gz]
#
# Or with Docker Compose:
#   DOCKER_CONTAINER=giras-db DB_NAME=giras_db DB_USER=giras DB_PASSWORD=secret \
#     ./scripts/test_restore_mysql.sh [path/to/backup.sql.gz]

BACKUP_DIR="${BACKUP_DIR:-./backups}"
DB_NAME="${DB_NAME:?DB_NAME is required}"
DB_USER="${DB_USER:?DB_USER is required}"
DB_PASSWORD="${DB_PASSWORD:?DB_PASSWORD is required}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DOCKER_CONTAINER="${DOCKER_CONTAINER:-}"
BACKUP_FILE="${1:-}"

if [ -z "${BACKUP_FILE}" ]; then
  BACKUP_FILE="$(ls -1t "${BACKUP_DIR}/${DB_NAME}_"*.sql.gz 2>/dev/null | head -n 1 || true)"
fi

if [ -z "${BACKUP_FILE}" ] || [ ! -f "${BACKUP_FILE}" ]; then
  echo "[restore-test] ERROR: Backup file not found (checked '${BACKUP_FILE:-${BACKUP_DIR}}')." >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
VERIFY_DB="${DB_NAME}_restore_verify_${TIMESTAMP}"

run_mysql() {
  if [ -n "${DOCKER_CONTAINER}" ]; then
    docker exec -i -e MYSQL_PWD="${DB_PASSWORD}" "${DOCKER_CONTAINER}" \
      mysql -u "${DB_USER}" "$@"
  else
    MYSQL_PWD="${DB_PASSWORD}" mysql -h "${DB_HOST}" -P "${DB_PORT}" -u "${DB_USER}" "$@"
  fi
}

cleanup() {
  echo "[restore-test] Cleaning up temporary database '${VERIFY_DB}'..."
  run_mysql -e "DROP DATABASE IF EXISTS \`${VERIFY_DB}\`;" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[restore-test] Validating gzip integrity of '${BACKUP_FILE}'..."
gzip -t "${BACKUP_FILE}"

echo "[restore-test] Creating isolated verification database '${VERIFY_DB}'..."
run_mysql -e "CREATE DATABASE \`${VERIFY_DB}\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"

echo "[restore-test] Restoring dump into '${VERIFY_DB}'..."
gzip -dc "${BACKUP_FILE}" | run_mysql "${VERIFY_DB}"

echo "[restore-test] Checking core tables and row counts..."
CORE_TABLES=(
  "auth_user"
  "accounts_participantprofile"
  "accounts_auditlog"
  "questions_question"
  "questions_questionversion"
  "exams_exam"
  "exams_assessmentrevision"
  "attempts_attempt"
  "attempts_attemptresponse"
  "billing_order"
)

for tbl in "${CORE_TABLES[@]}"; do
  count="$(run_mysql -N -B -e "SELECT COUNT(*) FROM \`${VERIFY_DB}\`.\`${tbl}\`;")"
  echo "  - ${tbl}: ${count} rows"
done

echo "[restore-test] PASS: Backup '${BACKUP_FILE}' restored and verified cleanly."

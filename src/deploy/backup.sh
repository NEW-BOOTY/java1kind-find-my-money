#!/bin/bash
# FIND MY MONEY™ — Database backup script
# Usage: ./deploy/backup.sh
# Schedule via cron: 0 2 * * * /Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money/deploy/backup.sh
#
# Copyright © Devin B. Royal. All Rights Reserved.

set -euo pipefail

APP_DIR="/Volumes/INTELLECTUAL-PROPERTY/Find-Money/find-my-money"
DB_PATH="${APP_DIR}/data/find_my_money.db"
BACKUP_DIR="${APP_DIR}/data/backups"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="${BACKUP_DIR}/find_my_money_${TIMESTAMP}.db"
KEEP_DAYS=30

mkdir -p "${BACKUP_DIR}"

if [ ! -f "${DB_PATH}" ]; then
  echo "[backup] ERROR: database not found at ${DB_PATH}" >&2
  exit 1
fi

# SQLite online backup — safe to run while app is live (WAL mode)
sqlite3 "${DB_PATH}" ".backup '${BACKUP_FILE}'"
echo "[backup] Created: ${BACKUP_FILE} ($(du -sh "${BACKUP_FILE}" | cut -f1))"

# Verify backup integrity
INTEGRITY=$( sqlite3 "${BACKUP_FILE}" "PRAGMA integrity_check;" )
if [ "${INTEGRITY}" != "ok" ]; then
  echo "[backup] ERROR: integrity check failed on ${BACKUP_FILE}: ${INTEGRITY}" >&2
  rm -f "${BACKUP_FILE}"
  exit 1
fi

# Verify audit chain in backup
"${APP_DIR}/.venv/bin/python" -m app.cli verify-audit --db "${BACKUP_FILE}" 2>/dev/null && \
  echo "[backup] Audit chain: OK" || \
  echo "[backup] WARNING: audit chain check failed on backup"

# Prune old backups
find "${BACKUP_DIR}" -name "find_my_money_*.db" -mtime +${KEEP_DAYS} -delete
echo "[backup] Pruned backups older than ${KEEP_DAYS} days"

echo "[backup] Done: ${BACKUP_FILE}"

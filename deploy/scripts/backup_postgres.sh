#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="/var/backups/smartprint_qr"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
DB_NAME="${DB_NAME:-smartprint_qr}"
DB_USER="${DB_USER:-smartprint_user}"

mkdir -p "$BACKUP_DIR"
pg_dump -U "$DB_USER" -h 127.0.0.1 -Fc "$DB_NAME" > "$BACKUP_DIR/${DB_NAME}_${TIMESTAMP}.dump"

# Keep last 14 days of database backups
find "$BACKUP_DIR" -name "*.dump" -type f -mtime +14 -delete
echo "Backup written to $BACKUP_DIR/${DB_NAME}_${TIMESTAMP}.dump"

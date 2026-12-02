#!/usr/bin/env sh
# Restore a backup made by backup.sh. Usage: ./scripts/restore.sh backups/trt-XXXX.sql.gz
set -e
[ -f "$1" ] || { echo "usage: $0 backups/file.sql.gz"; exit 1; }
docker compose stop trt
gunzip -c "$1" | docker compose exec -T db psql -U trt -d trt
docker compose start trt

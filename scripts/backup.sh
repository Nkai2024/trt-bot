#!/usr/bin/env sh
# PostgreSQL backup (docker-compose). Usage: ./scripts/backup.sh  -> backups/trt-YYYYmmdd-HHMMSS.sql.gz
set -e
mkdir -p backups
F="backups/trt-$(date -u +%Y%m%d-%H%M%S).sql.gz"
docker compose exec -T db pg_dump -U trt -d trt | gzip > "$F"
echo "backup written to $F"

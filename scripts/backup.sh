#!/usr/bin/env sh
# Compressed logical backup of the PostgreSQL database into ./backups
set -eu
. ./.env
mkdir -p backups
file="backups/algo_$(date +%Y%m%d_%H%M%S).dump"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$file"
echo "wrote $file"

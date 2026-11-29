#!/usr/bin/env sh
# Restore a backup made by backup.sh. Stops the API and worker first.
set -eu
[ $# -eq 1 ] || { echo "usage: $0 backups/<file>.dump"; exit 1; }
. ./.env
docker compose stop backend worker
docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists < "$1"
docker compose start backend worker

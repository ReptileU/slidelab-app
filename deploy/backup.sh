#!/bin/sh
# Копия базы в deploy/backups/slidelab_<дата>.dump (в ней и заказы, и файлы). Для cron: 0 3 * * * /path/deploy/backup.sh
set -eu
cd "$(dirname "$0")"
mkdir -p backups
name="slidelab_$(date +%Y%m%d_%H%M).dump"
docker compose exec -T db pg_dump -U slidelab -Fc slidelab > "backups/$name"
# хранить последние 14 копий
ls -1t backups/slidelab_*.dump | tail -n +15 | xargs -r rm --
echo "backups/$name"

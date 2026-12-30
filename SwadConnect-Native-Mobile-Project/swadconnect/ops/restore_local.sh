#!/usr/bin/env bash
# Restore only into an explicitly named NEW local drill database.
set -euo pipefail
: "${PGHOST:?Set PGHOST}"; : "${PGUSER:?Set PGUSER}"
dump="${1:?Usage: restore_local.sh /private/path.dump swad_dr_NAME}"
target="${2:?Choose a new database named swad_dr_*}"
[[ "$target" =~ ^swad_dr_[a-z0-9_]{1,45}$ ]] || { echo "Refusing non-drill target"; exit 1; }
sha256sum -c "$dump.sha256"
pg_restore --list "$dump" >/dev/null
createdb "$target" # fails if DB already exists; no --clean or drop.
pg_restore --exit-on-error --no-owner --no-acl --dbname="$target" "$dump"
psql --dbname="$target" -v ON_ERROR_STOP=1 -c 'SELECT version FROM swad_schema_migrations ORDER BY version;'
echo "Isolated drill DB restored. Check users/orders/photos and decrypt known fixture with matching keys before sign-off."

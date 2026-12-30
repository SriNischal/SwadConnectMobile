#!/usr/bin/env bash
# Logical backup from an explicitly provided PG client connection environment.
set -euo pipefail
umask 077
: "${PGDATABASE:?Set PGDATABASE}"; : "${PGHOST:?Set PGHOST}"; : "${PGUSER:?Set PGUSER}"
out="${1:?Usage: backup_local.sh /private/non-repository/path.dump}"
case "$out" in /*.dump) ;; *) echo "Choose an absolute .dump path outside Git"; exit 1;; esac
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
dir="$(cd "$(dirname "$out")" && pwd -P)"
[[ "$dir/" != "$repo/"* && ! -e "$out" ]] || { echo "Refusing repository path or overwrite"; exit 1; }
tmp="$(mktemp "$dir/.swad-backup.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
pg_dump --format=custom --no-owner --no-acl --file="$tmp"
pg_restore --list "$tmp" >/dev/null
mv -n "$tmp" "$out"
sha256sum "$out" > "$out.sha256"
echo "Backup created. Store encrypted with the matching handover and field keys separately."

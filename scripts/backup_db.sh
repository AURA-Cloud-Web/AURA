#!/usr/bin/env bash
# Writes one encrypted backup of AURA's database, and proves that it restores.
#
#   DATABASE_URL=... BACKUP_PASSPHRASE=... scripts/backup_db.sh aura.dump.gpg
#
# Reads the live database and changes nothing in it. Needs Docker and gpg. See docs/backups.md.
set -euo pipefail
umask 077

out=${1:?name the file to write}
: "${DATABASE_URL:?}" "${BACKUP_PASSPHRASE:?}"
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
scratch=aura-backup-check-$$
trap 'rm -rf "$work"; docker rm -f "$scratch" >/dev/null 2>&1 || true' EXIT

if [ "${GITHUB_ACTIONS:-}" = true ]; then
  # The log of a public repository is public, and errors name the server and the user.
  python3 - <<'PY'
import os
from urllib.parse import unquote, urlsplit
url = urlsplit(os.environ["DATABASE_URL"])
for part in {url.hostname, url.username, url.password}:
    for text in {part, unquote(part or "")} - {None, "", "postgres", "localhost", "127.0.0.1"}:
        print(f"::add-mask::{text}")
PY
fi

# The dump tool may not be older than the server, so ask the server first.
image() { echo "mirror.gcr.io/library/postgres:$1"; }
ask() { docker run --rm --network host -e DATABASE_URL "$(image "${major:-17}")" sh -c 'exec psql "$DATABASE_URL" -XAtc "$1"' - "$1"; }
major=$(( $(ask "SHOW server_version_num") / 10000 ))
tables="SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
expected=$(ask "$tables")
[ "$expected" -gt 0 ] || { echo "The database has no tables, so there is nothing to back up." >&2; exit 1; }

# Only AURA's own schema. Supabase keeps its internals in others and makes them itself.
docker run --rm --network host -e DATABASE_URL "$(image "$major")" sh -c \
  'exec pg_dump "$DATABASE_URL" --format=custom --compress=9 --no-owner --schema=public --extension=btree_gist' > "$work/plain"
gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --symmetric --cipher-algo AES256 \
  --output "$work/backup.gpg" "$work/plain" 3<<<"$BACKUP_PASSPHRASE"
rm "$work/plain"

# A backup counts only once it has been restored, with the same script a person would use.
docker run -d --name "$scratch" -e POSTGRES_PASSWORD=check -p 127.0.0.1::5432 "$(image "$major")" >/dev/null
port=$(docker port "$scratch" 5432/tcp | head -n 1 | sed 's/.*://')
for _ in $(seq 60); do
  docker exec "$scratch" pg_isready -q -h 127.0.0.1 -U postgres && break
  sleep 1
done
copy=postgresql://postgres:check@127.0.0.1:$port/postgres
TARGET_URL=$copy "$here/restore_db.sh" "$work/backup.gpg"
restored=$(DATABASE_URL=$copy ask "$tables")
migrated=$(DATABASE_URL=$copy ask "SELECT count(*) > 0 FROM _migrations")
if [ "$restored" != "$expected" ] || [ "$migrated" != t ]; then
  echo "The restored copy has $restored of $expected tables, so this backup is not kept." >&2
  exit 1
fi

mv "$work/backup.gpg" "$out"
echo "Backed up and restored $expected tables: $(basename "$out"), $(du -h "$out" | cut -f1)."

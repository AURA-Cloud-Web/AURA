#!/usr/bin/env bash
# Restores a backup into an empty database.
#
#   TARGET_URL=... BACKUP_PASSPHRASE=... scripts/restore_db.sh aura.dump.gpg
#
# Stops if the database already has tables, so it cannot overwrite a live one.
set -euo pipefail
umask 077

file=${1:?name the backup to restore}
: "${TARGET_URL:?}" "${BACKUP_PASSPHRASE:?}"
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

run() { docker run --rm -i --network host -e TARGET_URL -v "$work:/work:ro" "mirror.gcr.io/library/postgres:${major:-17}" sh -c "$1"; }
major=$(( $(run 'exec psql "$TARGET_URL" -XAtc "SHOW server_version_num"') / 10000 ))
if [ "$(run "exec psql \"\$TARGET_URL\" -XAtc \"SELECT count(*) FROM pg_tables WHERE schemaname = 'public'\"")" != 0 ]; then
  echo "The target already has tables. Restore into an empty database." >&2
  exit 1
fi

gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt --output "$work/plain" "$file" 3<<<"$BACKUP_PASSPHRASE"
chmod 755 "$work"; chmod 644 "$work/plain"

# Roles are not part of a dump. Supabase has all of these but aura_app.
run 'exec psql "$TARGET_URL" -Xq -v ON_ERROR_STOP=1' <<'SQL'
DO $$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['aura_app', 'anon', 'authenticated', 'service_role'] LOOP
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', name);
    END IF;
  END LOOP;
END $$;
SQL

# The public schema and Supabase's own default grants exist in the target already.
run 'pg_restore --list /work/plain | grep -vE " (SCHEMA|COMMENT|ACL) - (SCHEMA )?public | DEFAULT ACL " > /tmp/list
     exec pg_restore --dbname="$TARGET_URL" --exit-on-error --single-transaction --no-owner --use-list=/tmp/list /work/plain'

# New tables on Supabase are open to its public API by default. Close them, as the migrations do.
run 'exec psql "$TARGET_URL" -Xq -v ON_ERROR_STOP=1' < "$here/../server/db/migrations/015_revoke_data_api_access.sql"

# The backend reads private rows as aura_app. A dump holds neither the membership nor the right to use
# the schema, and the migration that gives them counts as done in the restored database.
run 'exec psql "$TARGET_URL" -Xq -v ON_ERROR_STOP=1' <<'SQL'
GRANT USAGE ON SCHEMA public TO aura_app;
DO $$ BEGIN
  IF current_user <> 'aura_app' THEN GRANT aura_app TO CURRENT_USER; END IF;
  -- Asked of the catalogue, because a superuser may act as anyone.
  IF current_user <> 'aura_app' AND NOT EXISTS (
    SELECT FROM pg_auth_members WHERE roleid = 'aura_app'::regrole AND member = current_user::regrole
  ) THEN RAISE EXCEPTION 'The backend could not act as aura_app'; END IF;
END $$;
SET ROLE aura_app;
DO $$ BEGIN PERFORM FROM user_memories; END $$;
SQL
echo "Restored."

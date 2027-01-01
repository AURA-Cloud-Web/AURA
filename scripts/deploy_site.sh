#!/usr/bin/env bash
# Puts a built site live, and puts the last one back if the new one does not work.
#
# Run from the repository root after `vercel pull` and `vercel build --prod`.
# Needs VERCEL_TOKEN, VERCEL_ORG_ID, VERCEL_PROJECT_ID and SITE_URL (the public address).
set -euo pipefail

check() { python3 scripts/check_site.py "$1"; }
live_id() { vercel inspect "$SITE_URL" --json --token="$VERCEL_TOKEN" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }

previous=$(live_id)
echo "Live now: $previous"

# Upload with no visitors.
staged=$(vercel deploy --prebuilt --prod --skip-domain --token="$VERCEL_TOKEN" | grep -oE 'https?://[^ "]+' | tail -n 1)
echo "Uploaded: $staged"

result=0
check "$staged" || result=$?
# The upload and smoke checks can outlast the revision we checked before staging.
# Exit 3 means a protected preview, which we verify on the public address instead.
if [[ "$result" != 0 && "$result" != 3 ]] || ! node scripts/wait_for_api.mjs --once; then
  echo "::error::Pre-promotion checks failed. Keeping the previous site live."
  # The project's own vercel.app address can move when a build is uploaded, so make sure.
  [ "$(live_id)" = "$previous" ] || vercel rollback "$previous" --yes --token="$VERCEL_TOKEN"
  exit 1
fi

result=0
vercel promote "$staged" --yes --token="$VERCEL_TOKEN" && check "$SITE_URL" || result=$?
if [ "$result" != 0 ]; then
  echo "::error::The new site does not work for visitors. Putting $previous back."
  vercel rollback "$previous" --yes --token="$VERCEL_TOKEN"
  check "$SITE_URL"
  exit 1
fi
echo "Live: $staged"

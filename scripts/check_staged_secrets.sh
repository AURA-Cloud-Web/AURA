#!/usr/bin/env bash
# Local pre-commit check. Only inspect additions in the Git index, never send files or print values.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
if ! command -v gitleaks >/dev/null; then
  echo "Install Gitleaks 8.30.1 or newer to check staged changes." >&2
  exit 2
fi
exec gitleaks git --pre-commit --staged --redact=100 --no-banner --no-color .

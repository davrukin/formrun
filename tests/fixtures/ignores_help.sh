#!/usr/bin/env bash
set -euo pipefail

if [[ -n "${FORMRUN_SENTINEL_PATH:-}" ]]; then
  printf 'EXECUTED' > "$FORMRUN_SENTINEL_PATH"
fi

echo "Doing real work without handling --help"

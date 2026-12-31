#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  cat <<'EOF'
Usage: shell_tool.sh [OPTIONS] <input_file>

A sample shell executable for testing formrun --help parsing.

Options:
  -o, --output FILE        Write output to FILE (required)
  --retries NUM            Number of retry attempts
  --format {json,csv}      Output format
  --[no-]color             Enable or disable color output
  -v, --verbose            Enable verbose logging
  --api-token TOKEN        API token for authentication
  -h, --help               Show this help message and exit
  --version                Show version and exit

Examples:
  shell_tool.sh --fake-example FOO bar.txt
EOF
  exit 0
fi

exit_code=0
for arg in "$@"; do
  printf '%s\n' "$arg"
  if [[ "$arg" == --exit-code=* ]]; then
    exit_code="${arg#--exit-code=}"
  fi
done
exit "$exit_code"

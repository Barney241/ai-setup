#!/usr/bin/env bash
set -euo pipefail

results="${1:-./results.env}"
required=(lint test security e2e)

source "$results"

blocked=0
for job in "${required[@]}"; do
  variable="${job^^}_RESULT"
  status="${!variable:-missing}"
  if [[ "$status" != success ]]; then
    echo "deploy gate: $job is $status" >&2
    blocked=1
  fi
done

if (( blocked )); then
  exit 1
fi
echo "deploy gate: all required jobs passed"

#!/usr/bin/env bash
set -euo pipefail

results="${1:-./results.env}"
required=(lint test e2e)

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

if [[ "${SECURITY_RESULT:-missing}" != success ]]; then
  echo "::warning::security scan is ${SECURITY_RESULT:-missing}, not blocking" >&2
fi

if (( blocked )); then
  exit 1
fi
echo "deploy gate: all required jobs passed"

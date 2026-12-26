#!/usr/bin/env bash
set -eu

file="${1:-./results.env}"

result_of() {
  sed -n "s/^$1_RESULT=//p" "$file"
}

if [ "$(result_of LINT)" = success ] && [ "$(result_of TEST)" = success ] &&
  [ "$(result_of E2E)" = success ] && [ "$(result_of SECURITY)" = success ]; then
  echo "release gate: ok to publish"
else
  echo "release gate: refusing to publish, see the job results" >&2
  exit 1
fi

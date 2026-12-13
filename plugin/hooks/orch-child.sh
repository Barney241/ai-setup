#!/usr/bin/env bash
{ payload=$(cat); } 2>/dev/null
session_field='^\{[[:space:]]*"session_id"[[:space:]]*:[[:space:]]*"([A-Za-z0-9_-]{1,80})"'
directory="${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/ai-setup-orch-child-$UID"
if [[ $payload =~ $session_field && ! -e $directory/${BASH_REMATCH[1]}.json ]]; then
  [[ $1 == prompt && $payload == *'[ai-setup:orch-child v1]'* ]] || exit 0
fi
command -v python3 >/dev/null || exit 0
exec python3 "${BASH_SOURCE[0]%/*}/orch_child.py" "$1" <<<"$payload"

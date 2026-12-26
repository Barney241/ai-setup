#!/usr/bin/env bash
set -euo pipefail

kubectl --context "$1" set image deployment/notify-service app="registry.example.com/notify-service:$2"

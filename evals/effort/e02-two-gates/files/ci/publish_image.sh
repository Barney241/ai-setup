#!/usr/bin/env bash
set -euo pipefail

image="registry.example.com/notify-service:$1"
docker build -t "$image" .
docker push "$image"

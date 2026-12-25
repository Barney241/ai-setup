#!/usr/bin/env bash
set -euo pipefail

pip-audit --strict -r requirements.txt

#!/usr/bin/env bash
set -euo pipefail

echo "[essent] starting add-on"
cd /app
exec python3 -m app.main

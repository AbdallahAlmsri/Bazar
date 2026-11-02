#!/usr/bin/env bash
# Runs the three services as local Python processes (no Docker). Ctrl+C stops all of them.
#   pip install flask requests
#   bash scripts/run_local.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
mkdir -p data

PORT=8081 DB_PATH=data/catalog.db "$PY" catalog/app.py &
CATALOG=$!
PORT=8082 DB_PATH=data/orders.db CATALOG_URL=http://localhost:8081 "$PY" order/app.py &
ORDER=$!
PORT=8080 CATALOG_URL=http://localhost:8081 ORDER_URL=http://localhost:8082 "$PY" frontend/app.py &
FRONTEND=$!
trap 'kill $CATALOG $ORDER $FRONTEND 2>/dev/null; wait' INT TERM EXIT

for port in 8081 8082 8080; do
  for _ in $(seq 50); do
    "$PY" -c "import urllib.request; urllib.request.urlopen('http://localhost:$port/health', timeout=1)" 2>/dev/null && break
    sleep 0.2
  done
done
echo "Bazar.com is up: front-end http://localhost:8080 (Ctrl+C to stop)"
wait

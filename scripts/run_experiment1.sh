#!/usr/bin/env bash
# Runs Experiment 1 against docker compose: once with the cache, once without.
#   bash scripts/run_experiment1.sh [extra benchmark.py arguments]
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"

wait_up() {
  for _ in $(seq 60); do
    "$PY" -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health', timeout=1)" 2>/dev/null && return
    sleep 1
  done
  echo "front-end did not come up" >&2; exit 1
}

CACHE_ENABLED=true docker compose up -d --build
wait_up
"$PY" scripts/benchmark.py --label with-cache "$@"

CACHE_ENABLED=false docker compose up -d --force-recreate frontend
wait_up
"$PY" scripts/benchmark.py --label no-cache "$@"

CACHE_ENABLED=true docker compose up -d --force-recreate frontend

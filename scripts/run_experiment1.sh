#!/usr/bin/env bash
# Experiment 1 against docker compose, with the cache on and off, measured two ways:
#   host-*  the client runs on this machine and goes through Docker's port forwarding
#   net-*   the client runs inside the front-end container, on the Docker network
#   bash scripts/run_experiment1.sh [extra benchmark.py arguments]
# LABEL_PREFIX=repl- bash scripts/run_experiment1.sh   keeps this run apart from earlier results
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
export MSYS_NO_PATHCONV=1
PREFIX="${LABEL_PREFIX:-}"

wait_up() {
  for _ in $(seq 60); do
    "$PY" -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health', timeout=1)" 2>/dev/null && return
    sleep 1
  done
  echo "front-end did not come up" >&2; exit 1
}

run_net() {
  local container
  container=$(docker compose ps -q frontend)
  docker cp scripts/benchmark.py "$container":/tmp/benchmark.py
  docker compose exec -T frontend python /tmp/benchmark.py --label "$1" \
    --frontend http://localhost:8080 --catalog http://catalog1:8081 --out /tmp/results "${@:2}"
  mkdir -p docs/results
  docker cp "$container":/tmp/results/. docs/results/
}

for mode in true false; do
  suffix=$([ "$mode" = true ] && echo with-cache || echo no-cache)
  export CACHE_ENABLED=$mode
  docker compose up -d --build
  docker compose up -d --force-recreate frontend
  wait_up
  "$PY" scripts/benchmark.py --label "${PREFIX}host-$suffix" "$@"
  run_net "${PREFIX}net-$suffix" "$@"
done

export CACHE_ENABLED=true
docker compose up -d --force-recreate frontend

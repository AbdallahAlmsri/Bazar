#!/usr/bin/env bash
# Experiment 2 against docker compose, with cache invalidation on and off (the catalog replicas
# only invalidate when CATALOG_FRONTEND_URL is not set to an empty value).
#   bash scripts/run_experiment2.sh [extra experiment2.py arguments]
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1

run() {
  local label=$1; shift
  docker compose up -d --force-recreate --wait catalog1 catalog2
  docker compose up -d --wait
  docker compose exec -T frontend sh -c 'mkdir -p /tmp/results'
  docker cp scripts/experiment2.py "$(docker compose ps -q frontend)":/tmp/experiment2.py
  docker compose exec -T frontend python /tmp/experiment2.py --label "$label" \
    --frontend http://localhost:8080 --catalog1 http://catalog1:8081 --catalog2 http://catalog2:8081 \
    --out /tmp/results "$@"
  mkdir -p docs/results
  docker cp "$(docker compose ps -q frontend)":/tmp/results/. docs/results/
}

unset CATALOG_FRONTEND_URL
run invalidation-on "$@"

export CATALOG_FRONTEND_URL=""
run invalidation-off "$@"

unset CATALOG_FRONTEND_URL
docker compose up -d --force-recreate --wait catalog1 catalog2

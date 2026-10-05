#!/usr/bin/env bash
# psql via pinned Timescale image for hosts without a local psql binary.
# Mounts the repo at the same absolute path so \i /\ir absolute paths work,
# uses host networking so localhost:55433 reaches the Compose DB.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
exec docker run --rm --network host \
  -v "$ROOT:$ROOT" \
  timescale/timescaledb:2.15.3-pg16 \
  psql "$@"

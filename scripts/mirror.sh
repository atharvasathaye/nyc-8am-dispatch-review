#!/usr/bin/env bash
# Mirror the working copy (code, docs, git history; no venv or raw data) to the shared project folder.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DST="${1:-/mnt/project-files/dispatch-review}"
mkdir -p "$DST"
tar -C "$SRC" --exclude=.venv --exclude=data/raw --exclude=data/warehouse --exclude=__pycache__ \
    --exclude='*.egg-info' --exclude=dbt/target --exclude=dbt/logs -cf - . | tar -C "$DST" -xf -
echo "mirrored to $DST"

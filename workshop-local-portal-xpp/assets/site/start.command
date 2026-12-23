#!/bin/sh
set -eu
cd "$(dirname "$0")"
site_dir="$(pwd -P)"
target_dir="$(dirname "$(dirname "$site_dir")")"
exec "$target_dir/.venv/bin/python" -m uvicorn app:app --host 127.0.0.1 --port "${PORT:-8765}"

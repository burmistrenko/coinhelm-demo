#!/bin/sh
set -eu

coinhelm-migrate --config /app/config/config.toml --migrations-dir /app/migrations
coinhelm-demo-seed --config /app/config/config.toml --data /app/demo/closed_grids.jsonl.gz --if-enabled
exec coinhelm --config /app/config/config.toml --frontend-dir /app/frontend

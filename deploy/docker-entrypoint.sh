#!/bin/sh
set -eu

coinhelm-migrate --config /app/config/config.toml --migrations-dir /app/migrations
exec coinhelm --config /app/config/config.toml --frontend-dir /app/frontend

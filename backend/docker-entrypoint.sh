#!/usr/bin/env sh
set -eu

echo "running database migrations"
alembic upgrade head

exec "$@"

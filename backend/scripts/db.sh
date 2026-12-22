#!/usr/bin/env bash
# Start the local dev Postgres (same settings as docker-compose.yml, for machines without the compose plugin).
set -euo pipefail
if docker ps -a --format '{{.Names}}' | grep -qx wallet-slice-pg; then
  docker start wallet-slice-pg >/dev/null
else
  docker run -d --name wallet-slice-pg \
    -e POSTGRES_USER=wallet -e POSTGRES_PASSWORD=wallet -e POSTGRES_DB=wallet \
    -p 127.0.0.1:55441:5432 -v wallet_slice_pg:/var/lib/postgresql/data \
    postgres:16-alpine >/dev/null
fi
for i in $(seq 1 30); do
  docker exec wallet-slice-pg pg_isready -U wallet >/dev/null 2>&1 && { echo "postgres ready on 127.0.0.1:55441"; exit 0; }
  sleep 1
done
echo "postgres did not become ready" >&2; exit 1

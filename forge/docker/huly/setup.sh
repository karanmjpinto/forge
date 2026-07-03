#!/usr/bin/env bash
# Forge — Huly self-host setup notes & port remapping helper.
#
# Huly is an OPTIONAL, one-way task-tracking mirror for Forge. Forge Postgres
# is always the canonical source of truth; Huly (when enabled) is a read-only
# display surface fed by the Forge API.
#
# RAM DECISION (M0):
#   The constrained Huly stack (CockroachDB 2G + Elasticsearch 2G + Redpanda 1G
#   + MinIO 512M + app services) needs ~6GB. On this machine the measured RAM
#   headroom does not leave >=6GB once Huly is up, so the FALLBACK is active:
#     - a lightweight `task_tracking` table lives in Forge Postgres
#       (see ../postgres/init.sql), and
#     - a Next.js TaskBoard component renders it in Forge Web.
#   Huly remains fully defined (behind the "huly" compose profile) and can be
#   enabled later on a machine with more headroom.
#
# PORT REMAPPING (must never collide with existing services):
#   Off-limits host ports: 3000, 3030, 5432, 6379, 8123, 9000, 9090, 9091, 11434
#   Forge host ports:      5433 (postgres), 7233 (temporal), 8080 (temporal-ui)
#
#   Huly host-port assignments (all remapped, MinIO explicitly NOT 9000):
#     huly-front       8087  -> 8080   (Huly Web UI)
#     huly-minio      19000  -> 9000   (S3 API; remapped off ClickHouse's 9000)
#     huly-minio      19001  -> 9001   (console)
#     huly-cockroach  26257  -> 26257  (SQL)
#     huly-cockroach  26258  -> 8080   (admin UI; remapped off temporal-ui's 8080)
#     huly-elastic    19200  -> 9200   (HTTP)
#     huly-redpanda   19092  -> 9092   (Kafka API)
#     huly-redpanda   19644  -> 9644   (admin API)
#
# ENABLE HULY (only on a machine with >=6GB additional headroom):
#   1. Confirm image versions exist for your platform:
#        export HULY_VERSION=v0.6.501
#      (adjust to a published hardcoreeng/* tag if needed)
#   2. Set a strong shared secret:
#        export HULY_SECRET="$(openssl rand -hex 24)"
#   3. Start the stack:
#        docker compose --profile huly up -d
#   4. Verify: curl -sf http://localhost:8087 -o /dev/null && echo "Huly up"
#
# DISABLE / TEAR DOWN HULY:
#   docker compose --profile huly down

set -euo pipefail

echo "Huly is optional and currently gated behind the 'huly' compose profile."
echo "The lightweight task_tracking fallback is active by default."
echo "See the comments in this script and ../../docker-compose.yml to enable Huly."

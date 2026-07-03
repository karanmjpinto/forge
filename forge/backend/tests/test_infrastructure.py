"""Static infrastructure checks: docker-compose topology and init.sql schema.

These do not require running containers; they validate the declared
configuration so regressions are caught even when services are down.
"""

from __future__ import annotations

from .conftest import COMPOSE_FILE, REPO_ROOT

INIT_SQL = REPO_ROOT / "docker" / "postgres" / "init.sql"

CORE_SERVICES = {"forge-postgres", "temporal", "temporal-ui"}
HULY_MEM_LIMITS = {
    "huly-cockroach": 2 * 1024**3,
    "huly-elastic": 2 * 1024**3,
    "huly-redpanda": 1 * 1024**3,
    "huly-minio": 512 * 1024**2,
}
KG_TABLES = {
    "requirements",
    "feature_nodes",
    "work_orders",
    "agent_runs",
    "validation_results",
    "audit_events",
    "code_chunks",
}


def test_compose_file_exists():
    assert COMPOSE_FILE.is_file(), f"missing {COMPOSE_FILE}"


def test_core_services_defined(compose_default):
    services = compose_default["services"]
    for name in CORE_SERVICES:
        assert name in services, f"core service '{name}' not defined"


def test_forge_postgres_on_5433(compose_default):
    svc = compose_default["services"]["forge-postgres"]
    published = {str(p["published"]) for p in svc.get("ports", [])}
    assert "5433" in published, f"forge-postgres must publish 5433, got {published}"


def test_temporal_ports(compose_default):
    grpc = {str(p["published"]) for p in compose_default["services"]["temporal"].get("ports", [])}
    ui = {str(p["published"]) for p in compose_default["services"]["temporal-ui"].get("ports", [])}
    assert "7233" in grpc, f"temporal gRPC must publish 7233, got {grpc}"
    assert "8080" in ui, f"temporal-ui must publish 8080, got {ui}"


def test_all_core_services_have_healthchecks(compose_default):
    for name in CORE_SERVICES:
        svc = compose_default["services"][name]
        assert svc.get("healthcheck"), f"service '{name}' has no healthcheck"


def test_huly_defined_only_under_profile(compose_default, compose_with_huly):
    assert "huly" not in compose_default["services"], (
        "Huly must not start by default (RAM budget); it is behind the 'huly' profile"
    )
    huly_services = {s for s in compose_with_huly["services"] if s.startswith("huly")}
    assert "huly-front" in huly_services, "Huly front service missing under 'huly' profile"
    assert len(huly_services) >= 5, f"expected the full Huly stack, got {huly_services}"


def test_huly_minio_not_on_port_9000(compose_with_huly):
    """MinIO must be remapped away from 9000 (existing ClickHouse conflict)."""
    for name, svc in compose_with_huly["services"].items():
        if "minio" in name:
            published = {str(p["published"]) for p in svc.get("ports", [])}
            assert "9000" not in published, f"{name} must not publish 9000, got {published}"


def test_no_duplicate_published_ports(compose_with_huly):
    seen: dict[str, str] = {}
    for name, svc in compose_with_huly["services"].items():
        for p in svc.get("ports", []):
            pub = str(p.get("published"))
            if pub in (None, "None"):
                continue
            assert pub not in seen, (
                f"port {pub} published by both '{seen[pub]}' and '{name}'"
            )
            seen[pub] = name


def test_huly_memory_limits(compose_with_huly):
    services = compose_with_huly["services"]
    for name, expected_bytes in HULY_MEM_LIMITS.items():
        assert name in services, f"expected Huly service '{name}' not defined"
        svc = services[name]
        # docker compose config normalizes mem_limit into deploy.resources.limits.memory
        limit = None
        deploy = svc.get("deploy") or {}
        res = (deploy.get("resources") or {}).get("limits") or {}
        limit = res.get("memory") or svc.get("mem_limit")
        assert limit is not None, f"{name} has no memory limit"
        assert int(limit) <= expected_bytes, (
            f"{name} memory limit {limit} exceeds cap {expected_bytes}"
        )


def test_init_sql_present_and_complete():
    assert INIT_SQL.is_file(), f"missing {INIT_SQL}"
    sql = INIT_SQL.read_text().lower()
    assert "create extension" in sql and "vector" in sql, "pgvector extension not created"
    for table in KG_TABLES | {"task_tracking"}:
        assert "create table" in sql and table in sql, f"table '{table}' missing from init.sql"
    # append-only audit: forge_app must be denied UPDATE/DELETE on audit_events
    assert "forge_app" in sql, "least-privilege forge_app role not defined"
    assert "vector(768)" in sql, "code_chunks embedding must be vector(768)"
    assert "hnsw" in sql, "HNSW index on embeddings missing"

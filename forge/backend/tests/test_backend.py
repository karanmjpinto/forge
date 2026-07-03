"""Backend package sanity: importable, app instantiable, health endpoint works."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_forge_package_imports():
    import forge

    assert forge.__version__


def test_config_has_ollama_context_length():
    from forge.config import settings

    # default 4096 is insufficient for agent workloads; must be overridden
    assert settings.ollama_context_length == 32768


def test_app_health_endpoint():
    from forge.api import app

    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_api_route_modules_exist():
    # VAL-FOUND-029: forge/api/ contains route files
    from forge.api import (
        agent_runs,
        audit,
        feature_nodes,
        requirements,
        validation,
        work_orders,
    )

    for mod in (requirements, feature_nodes, work_orders, agent_runs, validation, audit):
        assert mod.router is not None

"""Dev-setup assertions: Ollama connectivity, Python venv, Next.js scaffold, repo layout.

Covers VAL-FOUND-020 through VAL-FOUND-029 — the forge-m0-dev-setup feature.
Integration tests that need live services are skipped when those services are
unavailable (so the suite still passes in CI without Ollama/Docker).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess

import pytest

from .conftest import REPO_ROOT

BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
VENV_PYTHON = BACKEND_DIR / ".venv" / "bin" / "python"

OLLAMA_HOST = "localhost"
OLLAMA_PORT = 11434


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _curl_available() -> bool:
    return shutil.which("curl") is not None


# ---------------------------------------------------------------------------
# VAL-FOUND-020: Ollama reachable from host
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _port_open(OLLAMA_HOST, OLLAMA_PORT), reason="Ollama not running")
@pytest.mark.skipif(not _curl_available(), reason="curl not available")
def test_ollama_reachable_from_host():
    """VAL-FOUND-020: curl http://localhost:11434/api/tags returns 200 with model list."""
    result = subprocess.run(
        ["curl", "-sf", f"http://{OLLAMA_HOST}:{OLLAMA_PORT}/api/tags"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"curl failed: {result.stderr}"
    import json

    data = json.loads(result.stdout)
    model_names = {m["name"] for m in data.get("models", [])}
    expected = {"qwen2.5:32b", "qwen2.5-coder", "deepseek-r1", "nomic-embed-text"}
    # Match by prefix since Ollama appends :latest to some tags
    found_tags = set()
    for expected_name in expected:
        for actual in model_names:
            if actual.startswith(expected_name):
                found_tags.add(expected_name)
    assert expected.issubset(found_tags), (
        f"Missing expected models. Expected {expected}, got {model_names}"
    )


# ---------------------------------------------------------------------------
# VAL-FOUND-021: Ollama reachable from within Forge containers
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _port_open(OLLAMA_HOST, OLLAMA_PORT), reason="Ollama not running")
def test_ollama_reachable_from_container():
    """VAL-FOUND-021: a Forge container can reach Ollama via host.docker.internal."""
    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    # Use the temporal container which has curl installed
    result = subprocess.run(
        [
            "docker", "exec", "forge-temporal",
            "curl", "-sf", "http://host.docker.internal:11434/api/tags",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if result.returncode != 0:
        pytest.skip(f"forge-temporal container not running or curl failed: {result.stderr}")
    import json

    data = json.loads(result.stdout)
    assert len(data.get("models", [])) > 0, "No models returned from container"


# ---------------------------------------------------------------------------
# VAL-FOUND-022: OLLAMA_CONTEXT_LENGTH set to 32768
# ---------------------------------------------------------------------------

def test_ollama_context_length_in_forge_config():
    """VAL-FOUND-022: Forge config has ollama_context_length=32768."""
    from forge.config import settings

    assert settings.ollama_context_length == 32768, (
        f"Expected 32768, got {settings.ollama_context_length}"
    )


# ---------------------------------------------------------------------------
# VAL-FOUND-023: Python 3.12 venv exists
# ---------------------------------------------------------------------------

def test_python_312_venv_exists():
    """VAL-FOUND-023: forge/backend/.venv exists with Python 3.12.x."""
    assert VENV_PYTHON.is_file(), f"venv python not found at {VENV_PYTHON}"
    result = subprocess.run(
        [str(VENV_PYTHON), "--version"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"python --version failed: {result.stderr}"
    version_str = result.stdout.strip()
    assert "Python 3.12" in version_str, (
        f"Expected Python 3.12.x, got '{version_str}'"
    )


# ---------------------------------------------------------------------------
# VAL-FOUND-024: Backend dependencies installed in venv
# ---------------------------------------------------------------------------

def test_backend_dependencies_installed():
    """VAL-FOUND-024: key packages are importable in the venv."""
    env = dict(os.environ)
    env["OPENHANDS_SUPPRESS_BANNER"] = "1"
    result = subprocess.run(
        [
            str(VENV_PYTHON), "-c",
            "import fastapi, sqlalchemy, asyncpg, pgvector, pydantic, "
            "temporalio, langgraph, langfuse, litellm, llama_index, "
            "openhands.sdk, tree_sitter, tree_sitter_language_pack; "
            "print('OK')",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0, (
        f"Import failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )
    assert "OK" in result.stdout


# ---------------------------------------------------------------------------
# VAL-FOUND-025: Backend project importable and FastAPI app starts
# ---------------------------------------------------------------------------

def test_backend_package_importable():
    """VAL-FOUND-025: forge package imports and FastAPI app is instantiable."""
    from forge import __version__
    from forge.api import app
    from forge.config import settings

    assert __version__, "forge.__version__ is empty"
    assert app.title == "Forge API"
    assert settings.api_port == 3100


def test_backend_health_endpoint():
    """VAL-FOUND-025: the /health endpoint responds via TestClient."""
    from fastapi.testclient import TestClient

    from forge.api import app

    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# VAL-FOUND-026: Next.js project exists in frontend directory
# ---------------------------------------------------------------------------

def test_nextjs_project_exists():
    """VAL-FOUND-026: frontend has package.json with next dep and src/app/ (App Router)."""
    import json

    pkg_json = FRONTEND_DIR / "package.json"
    assert pkg_json.is_file(), f"missing {pkg_json}"
    pkg = json.loads(pkg_json.read_text())
    assert "next" in pkg.get("dependencies", {}), "next not in dependencies"
    app_dir = FRONTEND_DIR / "src" / "app"
    assert app_dir.is_dir(), f"App Router dir missing: {app_dir}"
    assert (app_dir / "layout.tsx").is_file(), "layout.tsx missing"
    assert (app_dir / "page.tsx").is_file(), "page.tsx missing"


# ---------------------------------------------------------------------------
# VAL-FOUND-027: Frontend dependencies installed
# ---------------------------------------------------------------------------

def test_frontend_dependencies_installed():
    """VAL-FOUND-027: node_modules exists with next installed."""
    next_dir = FRONTEND_DIR / "node_modules" / "next"
    assert next_dir.is_dir(), f"node_modules/next not found at {next_dir}"


# ---------------------------------------------------------------------------
# VAL-FOUND-028: Next.js dev server starts and responds on port 3101
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not _port_open("localhost", 3101),
    reason="Next.js dev server not running on 3101",
)
@pytest.mark.skipif(not _curl_available(), reason="curl not available")
def test_nextjs_dev_server_responds():
    """VAL-FOUND-028: curl http://localhost:3101 returns HTTP 200 with HTML."""
    result = subprocess.run(
        ["curl", "-sf", "-o", "/dev/null", "-w", "%{http_code}",
         "http://localhost:3101"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"curl failed: {result.stderr}"
    assert result.stdout.strip() == "200", f"Expected 200, got {result.stdout}"


# ---------------------------------------------------------------------------
# VAL-FOUND-029: Repo directory structure matches architecture spec
# ---------------------------------------------------------------------------

def test_repo_directory_structure():
    """VAL-FOUND-029: forge has the expected top-level layout per architecture.md."""
    expected_top = {"docker-compose.yml", "docker", "backend", "frontend", "benchmark"}
    actual_top = {p.name for p in REPO_ROOT.iterdir() if not p.name.startswith(".")}
    assert expected_top.issubset(actual_top), (
        f"Missing top-level entries. Expected {expected_top}, got {actual_top}"
    )
    # docker subdirs
    docker_dir = REPO_ROOT / "docker"
    assert (docker_dir / "postgres" / "init.sql").is_file(), "docker/postgres/init.sql missing"
    assert (docker_dir / "temporal" / "config.yaml").is_file(), (
        "docker/temporal/config.yaml missing"
    )
    assert (docker_dir / "huly" / "setup.sh").is_file(), "docker/huly/setup.sh missing"
    # backend subdirs
    assert (BACKEND_DIR / "pyproject.toml").is_file(), "backend/pyproject.toml missing"
    api_dir = BACKEND_DIR / "forge" / "api"
    assert api_dir.is_dir(), f"forge/api dir missing at {api_dir}"
    for route_file in ("requirements.py", "feature_nodes.py", "work_orders.py",
                       "agent_runs.py", "validation.py", "audit.py"):
        assert (api_dir / route_file).is_file(), f"forge/api/{route_file} missing"
    # frontend subdirs
    assert (FRONTEND_DIR / "package.json").is_file(), "frontend/package.json missing"
    assert (FRONTEND_DIR / "src" / "app").is_dir(), "frontend/src/app missing"
    # benchmark subdirs
    assert (REPO_ROOT / "benchmark" / "tasks").is_dir(), "benchmark/tasks missing"
    assert (REPO_ROOT / "benchmark" / "results").is_dir(), "benchmark/results missing"

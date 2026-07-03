from __future__ import annotations

import json
import shutil
import socket
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]  # .../forge
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"

PG_HOST = "localhost"
PG_PORT = 5433


@lru_cache(maxsize=8)
def _compose_config(profile: str | None = None) -> dict:
    """Return the fully-resolved docker-compose config as a dict.

    Uses `docker compose config` so profiles and interpolation are resolved the
    same way the runtime does. Skips the test if docker is unavailable.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    cmd = ["docker", "compose", "-f", str(COMPOSE_FILE)]
    if profile:
        cmd += ["--profile", profile]
    cmd += ["config", "--format", "json"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        pytest.fail(f"`docker compose config` failed:\n{result.stderr}")
    return json.loads(result.stdout)


@pytest.fixture(scope="session")
def compose_default() -> dict:
    return _compose_config(None)


@pytest.fixture(scope="session")
def compose_with_huly() -> dict:
    return _compose_config("huly")


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def pg_available() -> bool:
    return _port_open(PG_HOST, PG_PORT)

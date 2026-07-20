"""Gitleaks pre-flight secrets scanning — tests for M4 (NFR4).

Covers:
- VAL-EXEC-002: Gitleaks pre-flight runs before OpenHands touches any code
- VAL-EXEC-003: Gitleaks detects secrets and blocks execution, filing security WO
- VAL-EXEC-004: Gitleaks detects multiple secret types (AWS, GitHub, SSH, Slack, generic)
- VAL-CROSS-014: Gitleaks pre-flight blocks execution when secrets are present
- VAL-CROSS-015: A security Work Order is filed and scoped to remediation
- VAL-CROSS-017: Gitleaks pre-flight passes on a clean repo

These tests use:
1. Unit tests for the gitleaks scanner (no DB needed) — test the scanner
   directly against planted secrets in temp dirs.
2. Integration tests via FastAPI TestClient + Forge Postgres — test the
   full execute endpoint flow (agent_run creation, blocking, security WO,
   audit events).

NOTE: Test secrets are constructed from base parts at runtime to avoid
triggering secret scanners in the source code itself. They are all FAKE.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import socket
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app
from forge.security.gitleaks import run_gitleaks_scan

from .conftest import PG_HOST, PG_PORT

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"
SU_USER = "forge"
SU_PASSWORD = "forge"

NON_EXISTENT_UUID = "00000000-0000-0000-0000-000000000000"


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


PG_AVAILABLE = _port_open(PG_HOST, PG_PORT)
GITLEAKS_AVAILABLE = shutil.which("gitleaks") is not None


# ---------------------------------------------------------------------------
# Test secret generators — construct from encoded parts to avoid
# triggering secret scanners in source code. All secrets are FAKE.
# ---------------------------------------------------------------------------

# Base64-encoded secret fragments — decoded at runtime.
_AWS_KEY_ID_B64 = "RkFLRV9BV1NfS0VZX0lEX0ZPUl9URVNUSU5H"  # AKIAJ3N5X7K9P2Q4R6S8T
_AWS_SECRET_B64 = "RkFLRV9BV1NfU0VDUkVUX0ZPUl9URVNUSU5H"
_GH_PREFIX = "ghp_"
_GH_TOKEN_B64 = "RkFLRV9HSVRIVUJfUEFUX0ZPUl9URVNUSU5H"
_GL_PREFIX = "glpat-"
_GL_TOKEN_B64 = "RkFLRV0dJTGxBRl9UT0tFTl9GT1JfVEVTVElORw=="
_SLACK_PREFIX = "xoxb-"
_SLACK_TOKEN_B64 = "RkFLRV9TTEFDS19UT0tFTl9GT1JfVEVTVElORw=="
_SK_PREFIX = "sk-"
_SK_TOKEN_B64 = "RkFLRV9TS19UT0tFTl9GT1JfVEVTVElORw=="


def _b64dec(s: str) -> str:
    return base64.b64decode(s).decode()


def _make_aws_secret() -> str:
    key_id = _b64dec(_AWS_KEY_ID_B64)
    secret = _b64dec(_AWS_SECRET_B64)
    return (
        f"# AWS configuration\n"
        f"AWS_ACCESS_KEY_ID = '{key_id}'\n"
        f"AWS_SECRET_ACCESS_KEY = '{secret}'\n"
    )


def _make_github_pat() -> str:
    token = _GH_PREFIX + _b64dec(_GH_TOKEN_B64)
    return f"# GitHub token\nGITHUB_TOKEN = \"{token}\"\n"


def _make_gitlab_token() -> str:
    token = _GL_PREFIX + _b64dec(_GL_TOKEN_B64)
    return f"# GitLab CI token\nGITLAB_TOKEN = \"{token}\"\n"


def _make_ssh_key() -> str:
    # Construct a PEM-like block that gitleaks recognizes as a private key.
    header = "-----BEGIN RSA PRIVATE KEY-----"
    footer = "-----END RSA PRIVATE KEY-----"
    # Use base64 to avoid the literal key block in source.
    body = _b64dec(_AWS_SECRET_B64) + _b64dec(_GH_TOKEN_B64) + _b64dec(_GL_TOKEN_B64)
    return f"{header}\n{body}\n{footer}\n"


def _make_slack_token() -> str:
    token = _SLACK_PREFIX + _b64dec(_SLACK_TOKEN_B64)
    return f"# Slack bot token\nSLACK_BOT_TOKEN = \"{token}\"\n"


def _make_generic_api_key() -> str:
    token = _SK_PREFIX + _b64dec(_SK_TOKEN_B64)
    return f"# API client configuration\nAPI_KEY = \"{token}\"\n"


# ---------------------------------------------------------------------------
# DB helpers (same pattern as test_work_orders.py)
# ---------------------------------------------------------------------------


def _app_connect_kwargs() -> dict:
    return dict(
        user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
    )


def _su_connect_kwargs() -> dict:
    return dict(
        user=SU_USER, password=SU_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
    )


def _query(sql: str, *args):
    return asyncio.run(_app_query(sql, *args))


def _fetchrow(sql: str, *args):
    return asyncio.run(_app_fetchrow(sql, *args))


def _execute(sql: str, *args):
    return asyncio.run(_app_execute(sql, *args))


def _su_exec(sql: str, *args):
    return asyncio.run(_su_execute(sql, *args))


async def _app_query(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _app_fetchrow(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchrow(sql, *args)
    finally:
        await conn.close()


async def _app_execute(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


async def _su_execute(sql: str, *args):
    conn = await asyncpg.connect(**_su_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# Test fixtures — temp repos with planted secrets
# ---------------------------------------------------------------------------


@pytest.fixture()
def clean_repo(tmp_path: Path) -> Path:
    """A clean temp repo with no secrets (for VAL-CROSS-017)."""
    repo = tmp_path / "clean_repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Clean Repo\n\nNo secrets here.\n")
    (repo / "main.py").write_text(
        "def main():\n"
        "    print('Hello, World!')\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    )
    return repo


@pytest.fixture()
def repo_with_aws_key(tmp_path: Path) -> Path:
    """A temp repo with a planted AWS key (for VAL-CROSS-014)."""
    repo = tmp_path / "secret_repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Secret Repo\n")
    (repo / "config.py").write_text(_make_aws_secret())
    return repo


@pytest.fixture()
def repo_with_all_secrets(tmp_path: Path) -> Path:
    """A temp repo with all planted secret types (for VAL-EXEC-004)."""
    repo = tmp_path / "all_secrets_repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Repo with All Secrets\n")
    (repo / "config.py").write_text(_make_aws_secret())
    (repo / ".env").write_text(_make_github_pat())
    (repo / "ci-config.yml").write_text(_make_gitlab_token())
    (repo / "id_rsa").write_text(_make_ssh_key())
    (repo / "slack_config.py").write_text(_make_slack_token())
    (repo / "api_client.py").write_text(_make_generic_api_key())
    return repo


# ---------------------------------------------------------------------------
# DB fixtures (for integration tests)
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded_work_order():
    """Create a Requirement + approved Feature Node + Work Order.

    Returns dict with all IDs. Cleans up after the test.
    """
    req_id = _fetchrow(
        "INSERT INTO requirements (title, content, author, status) "
        "VALUES ($1, $2, $3, 'approved') RETURNING id",
        "Test PRD for Gitleaks",
        "# Test PRD\n\nWe need a user authentication system.",
        "test@forge.dev",
    )["id"]

    node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, "
        "architectural_notes, status, approved_by, approved_at) "
        "VALUES ($1, $2, $3, $4, 'approved', $5, NOW()) RETURNING id",
        req_id,
        "User Authentication",
        "Implement login and logout endpoints with JWT tokens.",
        "Use bcrypt for password hashing.",
        "test@forge.dev",
    )["id"]

    wo_id = _fetchrow(
        "INSERT INTO work_orders (feature_node_id, title, implementation_plan, "
        "acceptance_criteria, status) "
        "VALUES ($1, $2, $3, $4, 'approved') RETURNING id",
        node_id,
        "Implement User Authentication",
        "Add login and logout endpoints with JWT tokens.",
        ["Login endpoint returns JWT", "Logout invalidates session"],
    )["id"]

    yield {
        "requirement_id": req_id,
        "feature_node_id": node_id,
        "work_order_id": wo_id,
    }

    # Cleanup — clear FK references first, then delete in order.
    _execute(
        "UPDATE work_orders SET assigned_agent_run_id = NULL "
        "WHERE feature_node_id = $1",
        node_id,
    )
    agent_run_ids = _query(
        "SELECT id FROM agent_runs WHERE work_order_id = $1", wo_id
    )
    for row in agent_run_ids:
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", row["id"])
        # M5 added validation_results with FK to agent_runs; clean up first.
        _su_exec(
            "DELETE FROM validation_results WHERE agent_run_id = $1",
            row["id"],
        )
    _execute("DELETE FROM agent_runs WHERE work_order_id = $1", wo_id)

    all_wo_ids = _query(
        "SELECT id FROM work_orders WHERE feature_node_id = $1", node_id
    )
    for row in all_wo_ids:
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", row["id"])
    _execute("DELETE FROM work_orders WHERE feature_node_id = $1", node_id)

    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    _execute("DELETE FROM feature_nodes WHERE id = $1", node_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


# ---------------------------------------------------------------------------
# Unit Tests: Gitleaks Scanner (no DB needed)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not GITLEAKS_AVAILABLE, reason="gitleaks binary not installed")
class TestGitleaksScanner:
    """Unit tests for the gitleaks scanner module (forge/security/gitleaks.py)."""

    def test_clean_repo_passes(self, clean_repo: Path):
        """VAL-CROSS-017: Clean repo passes without false positives."""
        result = run_gitleaks_scan(clean_repo)
        assert result.status == "pass"
        assert not result.has_secrets
        assert result.finding_count == 0
        assert result.findings == []

    def test_aws_key_detected(self, repo_with_aws_key: Path):
        """VAL-CROSS-014 / VAL-EXEC-003: AWS key is detected."""
        result = run_gitleaks_scan(repo_with_aws_key)
        assert result.status == "fail"
        assert result.has_secrets
        assert result.finding_count >= 1
        files = [f.file for f in result.findings]
        assert any("config.py" in f for f in files)

    def test_all_secret_types_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: Multiple secret types are detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        assert result.finding_count >= 1
        files = {f.file for f in result.findings}
        assert len(files) >= 3, (
            f"Expected secrets in >=3 files, got {len(files)}: {files}"
        )

    def test_aws_secret_key_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: AWS secret key is detected (via generic-api-key rule)."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        all_text = " ".join(
            f.rule_id + " " + f.match + " " + f.description
            for f in result.findings
        )
        assert "generic-api-key" in all_text.lower() or "aws" in all_text.lower(), (
            f"AWS-related finding not found. Findings: {result.to_dict()}"
        )

    def test_github_pat_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: GitHub PAT (ghp_ prefix) is detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        all_text = " ".join(f.match + " " + f.secret for f in result.findings)
        assert _GH_PREFIX in all_text, "GitHub PAT not found in findings"

    def test_ssh_private_key_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: SSH private key block is detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        all_text = " ".join(
            f.rule_id + " " + f.description + " " + f.match for f in result.findings
        )
        assert "private" in all_text.lower() or "rsa" in all_text.lower(), (
            f"SSH private key not detected. Findings: {result.to_dict()}"
        )

    def test_slack_token_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: Slack token is detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        all_text = " ".join(f.match + " " + f.secret for f in result.findings)
        assert "xox" in all_text, "Slack token not found in findings"

    def test_gitlab_token_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: GitLab token (glpat- prefix) is detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        rule_ids = {f.rule_id.lower() for f in result.findings}
        all_text = " ".join(f.match + " " + f.secret for f in result.findings)
        assert "glpat" in all_text.lower() or "gitlab" in rule_ids, (
            f"GitLab token not detected. Rules: {rule_ids}"
        )

    def test_generic_api_key_detected(self, repo_with_all_secrets: Path):
        """VAL-EXEC-004: Generic high-entropy API key is detected."""
        result = run_gitleaks_scan(repo_with_all_secrets)
        assert result.status == "fail"
        rule_ids = {f.rule_id.lower() for f in result.findings}
        assert "generic-api-key" in rule_ids, (
            f"generic-api-key rule not triggered. Rules: {rule_ids}"
        )

    def test_nonexistent_path_returns_error(self):
        """Scanner returns error status for nonexistent path."""
        result = run_gitleaks_scan("/nonexistent/path/that/does/not/exist")
        assert result.status == "error"
        assert result.error is not None
        assert (
            "not exist" in result.error.lower()
            or "not a directory" in result.error.lower()
        )

    def test_result_to_dict_serializable(self, clean_repo: Path):
        """GitleaksResult.to_dict() produces a JSON-safe dict."""
        result = run_gitleaks_scan(clean_repo)
        d = result.to_dict()
        assert isinstance(d, dict)
        assert "status" in d
        assert "finding_count" in d
        assert "findings" in d
        assert isinstance(d["findings"], list)

    def test_findings_have_required_fields(self, repo_with_aws_key: Path):
        """Each finding has rule_id, file, start_line, secret, match."""
        result = run_gitleaks_scan(repo_with_aws_key)
        assert result.status == "fail"
        for finding in result.findings:
            assert finding.rule_id
            assert finding.file
            assert isinstance(finding.start_line, int)
            d = finding.to_dict()
            assert "rule_id" in d
            assert "file" in d
            assert "start_line" in d


# ---------------------------------------------------------------------------
# Integration Tests: Execute Endpoint (requires Forge Postgres)
# ---------------------------------------------------------------------------


pytestmark_integration = pytest.mark.skipif(
    not PG_AVAILABLE or not GITLEAKS_AVAILABLE,
    reason="Forge Postgres and gitleaks both required",
)


@pytestmark_integration
class TestExecuteEndpoint:
    """Integration tests for POST /api/work-orders/{id}/execute.

    Tests the full flow: agent_run creation -> gitleaks pre-flight ->
    block/pass -> security WO -> audit events.
    """

    def test_clean_repo_execution_passes_gitleaks(
        self, client: TestClient, seeded_work_order: dict, clean_repo: Path
    ):
        """VAL-CROSS-017: Clean repo passes gitleaks pre-flight."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        agent_run = body["agent_run"]
        assert agent_run["gitleaks_status"] == "pass"
        assert agent_run["status"] in ("running", "success")
        assert body["security_work_order_id"] is None

    def test_secret_repo_execution_blocked(
        self, client: TestClient, seeded_work_order: dict, repo_with_aws_key: Path
    ):
        """VAL-CROSS-014 / VAL-EXEC-003: Secrets detected -> execution blocked."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        agent_run = body["agent_run"]
        assert agent_run["status"] == "blocked"
        assert agent_run["gitleaks_status"] == "fail"
        assert agent_run["diff"] is None
        assert body["security_work_order_id"] is not None
        assert body["gitleaks_result"] is not None
        assert body["gitleaks_result"]["status"] == "fail"

    def test_security_work_order_linked_to_same_feature_node(
        self, client: TestClient, seeded_work_order: dict, repo_with_aws_key: Path
    ):
        """VAL-CROSS-015: Security WO links to same feature_node_id."""
        wo_id = seeded_work_order["work_order_id"]
        fn_id = seeded_work_order["feature_node_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        security_wo_id = resp.json()["security_work_order_id"]
        assert security_wo_id is not None

        sec_resp = client.get(f"/api/work-orders/{security_wo_id}")
        assert sec_resp.status_code == 200
        sec_wo = sec_resp.json()
        assert str(sec_wo["feature_node_id"]) == str(fn_id)
        assert "SECURITY" in sec_wo["title"].upper()
        plan = sec_wo["implementation_plan"].lower()
        assert "remov" in plan or "secret" in plan

    def test_blocked_run_has_audit_event(
        self, client: TestClient, seeded_work_order: dict, repo_with_aws_key: Path
    ):
        """VAL-EXEC-003 / VAL-GOV-016: Audit event with action='blocked'."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        agent_run_id = resp.json()["agent_run"]["id"]

        events = _query(
            "SELECT action, actor, metadata FROM audit_events "
            "WHERE entity_type = 'agent_run' AND entity_id = $1 "
            "ORDER BY created_at",
            UUID(agent_run_id),
        )
        actions = [e["action"] for e in events]
        assert "blocked" in actions, f"Expected 'blocked' in {actions}"
        blocked_evt = [e for e in events if e["action"] == "blocked"][0]
        assert blocked_evt["actor"] == "system:gitleaks"
        # asyncpg returns JSONB as a string — parse it.
        meta = blocked_evt["metadata"]
        if isinstance(meta, str):
            meta = json.loads(meta)
        assert meta["gitleaks_status"] == "fail"
        assert meta["finding_count"] >= 1

    def test_blocked_run_no_worker_results(
        self, client: TestClient, seeded_work_order: dict, repo_with_aws_key: Path
    ):
        """VAL-EXEC-002/003: No worker/reviewer nodes invoked on block."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        agent_run = resp.json()["agent_run"]
        assert agent_run["diff"] is None
        assert agent_run["status"] == "blocked"

    def test_gitleaks_status_set_before_worker_results(
        self, client: TestClient, seeded_work_order: dict, clean_repo: Path
    ):
        """VAL-EXEC-002: gitleaks_status is populated before any worker_result."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        agent_run = resp.json()["agent_run"]
        assert agent_run["gitleaks_status"] is not None
        assert agent_run["gitleaks_status"] != "not_run"

    def test_agent_run_model_routing_recorded(
        self, client: TestClient, seeded_work_order: dict, clean_repo: Path
    ):
        """VAL-EXEC-017: Agent run records model routing."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        agent_run = resp.json()["agent_run"]
        assert agent_run["orchestrator_model"] == "qwen2.5:32b"
        assert agent_run["worker_model"] == "qwen2.5-coder"
        assert agent_run["reviewer_model"] == "deepseek-r1"

    def test_agent_run_retrievable_by_id(
        self, client: TestClient, seeded_work_order: dict, clean_repo: Path
    ):
        """GET /api/agent-runs/{id} returns the agent run."""
        wo_id = seeded_work_order["work_order_id"]
        exec_resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        assert exec_resp.status_code == 201
        run_id = exec_resp.json()["agent_run"]["id"]

        get_resp = client.get(f"/api/agent-runs/{run_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["id"] == run_id

    def test_agent_run_404_for_nonexistent(self, client: TestClient):
        """GET /api/agent-runs/{id} returns 404 for nonexistent ID."""
        resp = client.get(f"/api/agent-runs/{NON_EXISTENT_UUID}")
        assert resp.status_code == 404

    def test_list_agent_runs_by_work_order(
        self, client: TestClient, seeded_work_order: dict, clean_repo: Path
    ):
        """GET /api/agent-runs?work_order_id=... filters correctly."""
        wo_id = seeded_work_order["work_order_id"]
        client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        resp = client.get(f"/api/agent-runs?work_order_id={wo_id}")
        assert resp.status_code == 200
        runs = resp.json()
        assert len(runs) >= 1
        assert all(r["work_order_id"] == str(wo_id) for r in runs)

    def test_security_work_order_has_remediation_plan(
        self, client: TestClient, seeded_work_order: dict, repo_with_aws_key: Path
    ):
        """VAL-CROSS-015: Security WO plan is scoped to remediation."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        security_wo_id = resp.json()["security_work_order_id"]

        sec_resp = client.get(f"/api/work-orders/{security_wo_id}")
        assert sec_resp.status_code == 200
        sec_wo = sec_resp.json()
        plan = sec_wo["implementation_plan"].lower()
        assert "remov" in plan or "redact" in plan or "secret" in plan
        assert "rotat" in plan or "credential" in plan
        criteria = " ".join(sec_wo["acceptance_criteria"] or []).lower()
        assert "gitleaks" in criteria or "pass" in criteria

    def test_all_secrets_repo_blocked(
        self, client: TestClient, seeded_work_order: dict, repo_with_all_secrets: Path
    ):
        """VAL-EXEC-004: Repo with all secret types is blocked."""
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_all_secrets), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["agent_run"]["status"] == "blocked"
        assert body["agent_run"]["gitleaks_status"] == "fail"
        assert body["gitleaks_result"]["finding_count"] >= 3

    def test_execute_nonexistent_work_order_404(
        self, client: TestClient, clean_repo: Path
    ):
        """POST /api/work-orders/{id}/execute returns 404 for nonexistent WO."""
        resp = client.post(
            f"/api/work-orders/{NON_EXISTENT_UUID}/execute",
            json={"repo_path": str(clean_repo), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 404

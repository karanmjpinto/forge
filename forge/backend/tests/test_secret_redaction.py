"""Tests for secret redaction in gitleaks output (CRITICAL SECURITY FIX).

Verifies that raw secret and match values are never persisted to:
1. ``audit_events.metadata`` (immutable append-only table)
2. ``ExecuteResponse`` API response body

The fix adds ``to_redacted_dict()`` to ``GitleaksFinding`` and
``GitleaksResult``, uses it for all audit event metadata serialization in
``forge/agents/execution.py``, and adds a defense-in-depth model validator
on ``ExecuteResponse`` to strip secrets even if upstream code regresses.

Test secrets are constructed from base64-encoded parts at runtime to avoid
triggering secret scanners in the source code itself. They are all FAKE.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app
from forge.api.agent_run_schemas import AgentRunOut, ExecuteResponse
from forge.security.gitleaks import GitleaksFinding, GitleaksResult

from .conftest import PG_HOST, PG_PORT
from .test_gitleaks_preflight import (
    _make_aws_secret,
    _make_generic_api_key,
    _make_github_pat,
    _make_gitlab_token,
    _make_slack_token,
    _make_ssh_key,
)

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
# DB helpers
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
    """A clean temp repo with no secrets."""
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
    """A temp repo with a planted AWS key."""
    repo = tmp_path / "secret_repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Secret Repo\n")
    (repo / "config.py").write_text(_make_aws_secret())
    return repo


@pytest.fixture()
def repo_with_all_secrets(tmp_path: Path) -> Path:
    """A temp repo with all planted secret types."""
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
        "Test PRD for Secret Redaction",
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
# Unit Tests: GitleaksFinding.to_redacted_dict()
# ---------------------------------------------------------------------------


class TestGitleaksFindingRedaction:
    """Unit tests for GitleaksFinding.to_redacted_dict()."""

    def test_redacted_dict_excludes_secret(self):
        """to_redacted_dict() must not contain the secret field."""
        finding = GitleaksFinding(
            rule_id="aws-access-token",
            description="AWS Access Key",
            file="config.py",
            start_line=5,
            end_line=5,
            secret="AKIAJ3N5X7K9P2Q4R6S8T",
            match="AKIAJ3N5X7K9P2Q4R6S8T",
        )
        d = finding.to_redacted_dict()
        assert "secret" not in d, f"secret field found in redacted dict: {d}"
        assert "match" not in d, f"match field found in redacted dict: {d}"

    def test_redacted_dict_excludes_match(self):
        """to_redacted_dict() must not contain the match field."""
        finding = GitleaksFinding(
            rule_id="github-pat",
            description="GitHub Personal Access Token",
            file=".env",
            start_line=1,
            end_line=1,
            secret="FAKE_GITHUB_PAT_FOR_TESTING",
            match="FAKE_GITHUB_PAT_FOR_TESTING",
        )
        d = finding.to_redacted_dict()
        assert "match" not in d
        assert "secret" not in d

    def test_redacted_dict_preserves_other_fields(self):
        """to_redacted_dict() preserves rule_id, description, file, lines."""
        finding = GitleaksFinding(
            rule_id="aws-access-token",
            description="AWS Access Key",
            file="config.py",
            start_line=5,
            end_line=7,
            secret="AKIAJ3N5X7K9P2Q4R6S8T",
            match="AKIAJ3N5X7K9P2Q4R6S8T",
        )
        d = finding.to_redacted_dict()
        assert d["rule_id"] == "aws-access-token"
        assert d["description"] == "AWS Access Key"
        assert d["file"] == "config.py"
        assert d["start_line"] == 5
        assert d["end_line"] == 7

    def test_redacted_dict_has_secret_redacted_flag(self):
        """to_redacted_dict() includes a secret_redacted boolean flag."""
        finding = GitleaksFinding(
            rule_id="aws-access-token",
            description="AWS Access Key",
            file="config.py",
            start_line=5,
            end_line=5,
            secret="AKIAJ3N5X7K9P2Q4R6S8T",
            match="AKIAJ3N5X7K9P2Q4R6S8T",
        )
        d = finding.to_redacted_dict()
        assert d.get("secret_redacted") is True

    def test_to_dict_still_contains_secret(self):
        """to_dict() still contains secret for internal use."""
        finding = GitleaksFinding(
            rule_id="aws-access-token",
            description="AWS Access Key",
            file="config.py",
            start_line=5,
            end_line=5,
            secret="AKIAJ3N5X7K9P2Q4R6S8T",
            match="AKIAJ3N5X7K9P2Q4R6S8T",
        )
        d = finding.to_dict()
        assert "secret" in d
        assert "match" in d
        assert d["secret"] == "AKIAJ3N5X7K9P2Q4R6S8T"

    def test_redacted_dict_is_json_serializable(self):
        """to_redacted_dict() produces a JSON-serializable dict."""
        finding = GitleaksFinding(
            rule_id="aws-access-token",
            description="AWS Access Key",
            file="config.py",
            start_line=5,
            end_line=5,
            secret="AKIAJ3N5X7K9P2Q4R6S8T",
            match="AKIAJ3N5X7K9P2Q4R6S8T",
        )
        d = finding.to_redacted_dict()
        # Should not raise
        json_str = json.dumps(d)
        parsed = json.loads(json_str)
        assert "secret" not in parsed
        assert "match" not in parsed


# ---------------------------------------------------------------------------
# Unit Tests: GitleaksResult.to_redacted_dict()
# ---------------------------------------------------------------------------


class TestGitleaksResultRedaction:
    """Unit tests for GitleaksResult.to_redacted_dict()."""

    def test_result_redacted_excludes_secrets_in_findings(self):
        """GitleaksResult.to_redacted_dict() excludes secret/match in findings."""
        findings = [
            GitleaksFinding(
                rule_id="aws-access-token",
                description="AWS Access Key",
                file="config.py",
                start_line=5,
                end_line=5,
                secret="AKIAJ3N5X7K9P2Q4R6S8T",
                match="AKIAJ3N5X7K9P2Q4R6S8T",
            ),
            GitleaksFinding(
                rule_id="github-pat",
                description="GitHub PAT",
                file=".env",
                start_line=1,
                end_line=1,
                secret="FAKE_GITHUB_PAT_FOR_TESTING",
                match="FAKE_GITHUB_PAT_FOR_TESTING",
            ),
        ]
        result = GitleaksResult(
            status="fail",
            findings=findings,
            scan_duration_seconds=1.5,
            binary_path="/usr/local/bin/gitleaks",
        )
        d = result.to_redacted_dict()
        assert d["status"] == "fail"
        assert d["finding_count"] == 2
        assert len(d["findings"]) == 2
        for f in d["findings"]:
            assert "secret" not in f, f"secret found in redacted finding: {f}"
            assert "match" not in f, f"match found in redacted finding: {f}"
            assert f.get("secret_redacted") is True

    def test_result_redacted_pass_case(self):
        """GitleaksResult.to_redacted_dict() works for pass status (no findings)."""
        result = GitleaksResult(
            status="pass",
            findings=[],
            scan_duration_seconds=0.5,
            binary_path="/usr/local/bin/gitleaks",
        )
        d = result.to_redacted_dict()
        assert d["status"] == "pass"
        assert d["finding_count"] == 0
        assert d["findings"] == []

    def test_result_to_dict_still_has_secrets(self):
        """GitleaksResult.to_dict() still contains secrets for internal use."""
        findings = [
            GitleaksFinding(
                rule_id="aws-access-token",
                description="AWS Access Key",
                file="config.py",
                start_line=5,
                end_line=5,
                secret="AKIAJ3N5X7K9P2Q4R6S8T",
                match="AKIAJ3N5X7K9P2Q4R6S8T",
            ),
        ]
        result = GitleaksResult(status="fail", findings=findings)
        d = result.to_dict()
        assert d["findings"][0]["secret"] == "AKIAJ3N5X7K9P2Q4R6S8T"
        assert "match" in d["findings"][0]


# ---------------------------------------------------------------------------
# Unit Tests: ExecuteResponse defense-in-depth validator
# ---------------------------------------------------------------------------


class TestExecuteResponseRedaction:
    """Unit tests for ExecuteResponse secret redaction validator."""

    def _make_agent_run_dict(self) -> dict:
        """Create a minimal agent_run dict for AgentRunOut validation."""
        return {
            "id": "00000000-0000-0000-0000-000000000001",
            "work_order_id": "00000000-0000-0000-0000-000000000002",
            "orchestrator_model": "qwen2.5:32b",
            "worker_model": "qwen2.5-coder",
            "reviewer_model": "deepseek-r1",
            "status": "blocked",
            "gitleaks_status": "fail",
        }

    def test_execute_response_redacts_unredacted_gitleaks_result(self):
        """ExecuteResponse strips secret/match even if upstream passes raw data."""
        raw_gitleaks = {
            "status": "fail",
            "finding_count": 1,
            "findings": [
                {
                    "rule_id": "aws-access-token",
                    "description": "AWS Access Key",
                    "file": "config.py",
                    "start_line": 5,
                    "end_line": 5,
                    "secret": "AKIAJ3N5X7K9P2Q4R6S8T",
                    "match": "AKIAJ3N5X7K9P2Q4R6S8T",
                }
            ],
            "error": None,
            "scan_duration_seconds": 1.5,
            "binary_path": "/usr/local/bin/gitleaks",
        }
        resp = ExecuteResponse(
            agent_run=AgentRunOut.model_validate(self._make_agent_run_dict()),
            gitleaks_result=raw_gitleaks,
        )
        assert resp.gitleaks_result is not None
        for f in resp.gitleaks_result["findings"]:
            assert "secret" not in f, f"secret leaked through ExecuteResponse: {f}"
            assert "match" not in f, f"match leaked through ExecuteResponse: {f}"

    def test_execute_response_preserves_other_fields(self):
        """ExecuteResponse redaction preserves non-secret fields."""
        raw_gitleaks = {
            "status": "fail",
            "finding_count": 1,
            "findings": [
                {
                    "rule_id": "aws-access-token",
                    "description": "AWS Access Key",
                    "file": "config.py",
                    "start_line": 5,
                    "end_line": 5,
                    "secret": "AKIAJ3N5X7K9P2Q4R6S8T",
                    "match": "AKIAJ3N5X7K9P2Q4R6S8T",
                }
            ],
        }
        resp = ExecuteResponse(
            agent_run=AgentRunOut.model_validate(self._make_agent_run_dict()),
            gitleaks_result=raw_gitleaks,
        )
        f = resp.gitleaks_result["findings"][0]
        assert f["rule_id"] == "aws-access-token"
        assert f["file"] == "config.py"
        assert f["start_line"] == 5

    def test_execute_response_none_gitleaks_result(self):
        """ExecuteResponse with None gitleaks_result works fine."""
        resp = ExecuteResponse(
            agent_run=AgentRunOut.model_validate(self._make_agent_run_dict()),
            gitleaks_result=None,
        )
        assert resp.gitleaks_result is None

    def test_execute_response_already_redacted_passes_through(self):
        """ExecuteResponse with already-redacted data works correctly."""
        redacted = {
            "status": "fail",
            "finding_count": 1,
            "findings": [
                {
                    "rule_id": "aws-access-token",
                    "description": "AWS Access Key",
                    "file": "config.py",
                    "start_line": 5,
                    "end_line": 5,
                    "secret_redacted": True,
                }
            ],
        }
        resp = ExecuteResponse(
            agent_run=AgentRunOut.model_validate(self._make_agent_run_dict()),
            gitleaks_result=redacted,
        )
        f = resp.gitleaks_result["findings"][0]
        assert "secret" not in f
        assert f.get("secret_redacted") is True

    def test_execute_response_multiple_findings_all_redacted(self):
        """ExecuteResponse redacts secrets from all findings."""
        raw_gitleaks = {
            "status": "fail",
            "finding_count": 3,
            "findings": [
                {
                    "rule_id": "aws-access-token",
                    "description": "AWS Key",
                    "file": "a.py",
                    "start_line": 1,
                    "end_line": 1,
                    "secret": "AKIAJ3N5X7K9P2Q4R6S8T",
                    "match": "AKIAJ3N5X7K9P2Q4R6S8T",
                },
                {
                    "rule_id": "github-pat",
                    "description": "GitHub PAT",
                    "file": "b.py",
                    "start_line": 2,
                    "end_line": 2,
                    "secret": "FAKE_GITHUB_PAT_FOR_TESTING",
                    "match": "FAKE_GITHUB_PAT_FOR_TESTING",
                },
                {
                    "rule_id": "slack-token",
                    "description": "Slack Token",
                    "file": "c.py",
                    "start_line": 3,
                    "end_line": 3,
                    "secret": "FAKE_SLACK_TOKEN_FOR_TESTING",
                    "match": "FAKE_SLACK_TOKEN_FOR_TESTING",
                },
            ],
        }
        resp = ExecuteResponse(
            agent_run=AgentRunOut.model_validate(self._make_agent_run_dict()),
            gitleaks_result=raw_gitleaks,
        )
        for f in resp.gitleaks_result["findings"]:
            assert "secret" not in f
            assert "match" not in f


# ---------------------------------------------------------------------------
# Integration Tests: Audit events and API responses don't contain secrets
# ---------------------------------------------------------------------------

pytestmark_integration = pytest.mark.skipif(
    not PG_AVAILABLE or not GITLEAKS_AVAILABLE,
    reason="Forge Postgres and gitleaks both required",
)


@pytestmark_integration
class TestAuditEventSecretRedaction:
    """Integration tests verifying audit events don't contain raw secrets.

    These tests run the full execute endpoint with planted secrets, then
    inspect the audit_events table to confirm no raw secret values are
    persisted in the immutable append-only audit log.
    """

    def test_audit_event_blocked_has_no_raw_secret(
        self, client, seeded_work_order, repo_with_aws_key
    ):
        """Audit event for blocked run must not contain raw secret values."""

        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201, resp.text
        agent_run_id = resp.json()["agent_run"]["id"]

        # Query all audit events for this agent_run
        async def _fetch_events():
            conn = await asyncpg.connect(**_app_connect_kwargs())
            try:
                rows = await conn.fetch(
                    "SELECT action, metadata FROM audit_events "
                    "WHERE entity_type = 'agent_run' AND entity_id = $1",
                    UUID(agent_run_id),
                )
                return rows
            finally:
                await conn.close()

        events = asyncio.run(_fetch_events())

        # Serialize all audit event metadata to a single string and search
        # for any raw secret value. No secret should appear anywhere.
        all_metadata_str = ""
        for evt in events:
            meta = evt["metadata"]
            if isinstance(meta, str):
                all_metadata_str += meta
            else:
                all_metadata_str += json.dumps(meta)

        # The AWS key ID prefix should NOT appear in audit event metadata
        assert "AKIA" not in all_metadata_str, (
            "Raw AWS key prefix 'AKIA' found in audit event metadata — "
            "secret redaction failed!"
        )
        # Also check that 'secret' key does not appear in any finding dict
        for evt in events:
            meta = evt["metadata"]
            if isinstance(meta, str):
                meta = json.loads(meta)
            findings = meta.get("findings", [])
            if findings:
                for f in findings:
                    if isinstance(f, dict):
                        assert "secret" not in f, (
                            f"'secret' key found in audit finding: {f}"
                        )
                        assert "match" not in f, (
                            f"'match' key found in audit finding: {f}"
                        )
            # Also check gitleaks_findings key (used in security WO audit event)
            gitleaks_findings = meta.get("gitleaks_findings", {})
            if isinstance(gitleaks_findings, dict):
                inner_findings = gitleaks_findings.get("findings", [])
                for f in inner_findings:
                    if isinstance(f, dict):
                        assert "secret" not in f, (
                            f"'secret' key found in gitleaks_findings: {f}"
                        )
                        assert "match" not in f, (
                            f"'match' key found in gitleaks_findings: {f}"
                        )

    def test_api_response_has_no_raw_secret(
        self, client, seeded_work_order, repo_with_aws_key
    ):
        """ExecuteResponse API body must not contain raw secret values."""

        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()

        # The response body (serialized to JSON) must not contain raw secrets
        body_str = json.dumps(body)

        # Check for AWS key prefix
        assert "AKIA" not in body_str, (
            "Raw AWS key prefix found in API response body — "
            "secret redaction failed!"
        )

        # Check gitleaks_result findings don't have secret/match keys
        gitleaks_result = body.get("gitleaks_result")
        if gitleaks_result:
            for f in gitleaks_result.get("findings", []):
                assert "secret" not in f, (
                    f"'secret' key found in API response finding: {f}"
                )
                assert "match" not in f, (
                    f"'match' key found in API response finding: {f}"
                )

    def test_audit_event_security_wo_has_no_raw_secret(
        self, client, seeded_work_order, repo_with_aws_key
    ):
        """Security Work Order audit event must not contain raw secrets."""

        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={"repo_path": str(repo_with_aws_key), "actor": "test@forge.dev"},
        )
        assert resp.status_code == 201
        security_wo_id = resp.json()["security_work_order_id"]

        # Query audit events for the security work order
        async def _fetch_events():
            conn = await asyncpg.connect(**_app_connect_kwargs())
            try:
                rows = await conn.fetch(
                    "SELECT action, metadata FROM audit_events "
                    "WHERE entity_type = 'work_order' AND entity_id = $1 "
                    "AND action = 'created'",
                    UUID(security_wo_id),
                )
                return rows
            finally:
                await conn.close()

        events = asyncio.run(_fetch_events())
        assert len(events) >= 1

        for evt in events:
            meta = evt["metadata"]
            if isinstance(meta, str):
                meta = json.loads(meta)
            meta_str = json.dumps(meta)
            assert "AKIA" not in meta_str, (
                "Raw AWS key found in security WO audit event metadata"
            )
            gitleaks_findings = meta.get("gitleaks_findings", {})
            if isinstance(gitleaks_findings, dict):
                for f in gitleaks_findings.get("findings", []):
                    if isinstance(f, dict):
                        assert "secret" not in f
                        assert "match" not in f

    def test_existing_detection_tests_still_pass_with_redaction(
        self, client, seeded_work_order, repo_with_all_secrets
    ):
        """Existing gitleaks detection still works with redacted output.

        The detection logic (status=fail, finding_count, file names) still
        works correctly when using redacted dicts. This ensures the redaction
        fix doesn't break existing detection tests.
        """
        wo_id = seeded_work_order["work_order_id"]
        resp = client.post(
            f"/api/work-orders/{wo_id}/execute",
            json={
                "repo_path": str(repo_with_all_secrets),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()

        # Detection still works
        assert body["agent_run"]["status"] == "blocked"
        assert body["agent_run"]["gitleaks_status"] == "fail"

        gitleaks_result = body["gitleaks_result"]
        assert gitleaks_result["status"] == "fail"
        assert gitleaks_result["finding_count"] >= 3

        # But no raw secrets in the output
        body_str = json.dumps(body)
        assert "AKIA" not in body_str
        assert "ghp_" not in body_str
        assert "xox" not in body_str

        # Findings have useful metadata but no secret/match
        for f in gitleaks_result["findings"]:
            assert "rule_id" in f
            assert "file" in f
            assert "secret" not in f
            assert "match" not in f

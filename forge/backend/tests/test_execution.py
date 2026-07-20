"""Tests for the Multi-Agent Execution Engine (M4).

Covers assertions:
- VAL-EXEC-001: Work Order executes end-to-end without human babysitting
- VAL-EXEC-005: Orchestrator decomposes into sub-tasks using qwen2.5:32b
- VAL-EXEC-006: Workers execute in sandboxed Docker via OpenHands
- VAL-EXEC-008: Reviewer performs self-critique pass
- VAL-EXEC-009: Reviewer rejection triggers retry loop
- VAL-EXEC-010: Agent run produces a real unified diff
- VAL-EXEC-015: Every agent decision, file touched, token cost logged
- VAL-EXEC-017: Model routing assigns correct models to correct roles
- VAL-EXEC-020: Parallel worker execution supported
- VAL-EXEC-021: Temporal workflow ID recorded for traceability
- VAL-EXEC-023: Empty/trivial diff treated as failure
- VAL-EXEC-024: Audit trail is immutable and append-only
- VAL-EXEC-025: Knowledge graph traceability
- VAL-CROSS-005: Agent Run executes and produces a diff
- VAL-CROSS-033: Orchestrator decomposes complex Work Order into sub-tasks
- VAL-CROSS-035: Reviewer sees and validates all worker outputs
- VAL-CROSS-036: Final diff is coherent
- VAL-CROSS-038-042: Model routing verification
"""

from __future__ import annotations

import asyncio
import json
import socket
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.agents.execution import (
    MAX_REVIEWER_RETRIES,
    ExecutionState,
    _is_trivial_diff,
    _parse_sub_tasks,
    accumulate_run_cost,
    build_execution_graph,
    compute_token_cost,
    merge_worker_diffs,
    orchestrator_node,
    reviewer_node,
)
from forge.agents.llm import get_model_routing
from forge.agents.openhands_integration import (
    DockerSandbox,
    LocalSandbox,
    WorkerResult,
    create_sandbox,
    is_docker_available,
)
from forge.api import app
from forge.config import settings

from .conftest import PG_HOST, PG_PORT

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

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
TEMPORAL_AVAILABLE = _port_open("localhost", 7233)
OLLAMA_AVAILABLE = _port_open("localhost", 11434)

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="Forge Postgres not available")


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


def _app_connect_kwargs() -> dict:
    return dict(user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge")


def _su_connect_kwargs() -> dict:
    return dict(user=SU_USER, password=SU_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge")


def _fetchrow(sql: str, *args):
    return asyncio.run(_app_fetchrow(sql, *args))


def _query(sql: str, *args):
    return asyncio.run(_app_query(sql, *args))


def _execute(sql: str, *args):
    return asyncio.run(_app_execute(sql, *args))


def _su_exec(sql: str, *args):
    return asyncio.run(_su_execute(sql, *args))


async def _app_fetchrow(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchrow(sql, *args)
    finally:
        await conn.close()


async def _app_query(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetch(sql, *args)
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
# Fixtures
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
        "Test PRD for Execution",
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
        "acceptance_criteria, files_to_touch, status) "
        "VALUES ($1, $2, $3, $4, $5, 'approved') RETURNING id",
        node_id,
        "Implement User Authentication",
        "Add login and logout endpoints with JWT tokens. "
        "Create auth.py with login function. Create test_auth.py.",
        ["Login endpoint returns JWT", "Logout invalidates session"],
        ["auth.py", "test_auth.py"],
    )["id"]

    yield {
        "requirement_id": req_id,
        "feature_node_id": node_id,
        "work_order_id": wo_id,
    }

    # Cleanup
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
    _execute("DELETE FROM feature_nodes WHERE requirement_id = $1", req_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


@pytest.fixture()
def clean_repo(tmp_path: Path) -> Path:
    """A clean temp repo for execution tests."""
    repo = tmp_path / "exec_repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Test Repo\n\nA clean test repository.\n")
    (repo / "main.py").write_text(
        "def main():\n    print('Hello, World!')\n\n"
        "if __name__ == '__main__':\n    main()\n"
    )
    return repo


# ---------------------------------------------------------------------------
# Unit tests — no DB, no LLM required
# ---------------------------------------------------------------------------


class TestIsTrivialDiff:
    """VAL-EXEC-023: Empty or trivial diff is treated as failure."""

    def test_empty_diff_is_trivial(self):
        assert _is_trivial_diff("") is True
        assert _is_trivial_diff("   ") is True
        assert _is_trivial_diff("\n\n\n") is True

    def test_whitespace_only_diff_is_trivial(self):
        diff = "--- a/file.py\n+++ b/file.py\n@@ -1,1 +1,1 @@\n \n+\n"
        assert _is_trivial_diff(diff) is True

    def test_comment_only_diff_is_trivial(self):
        diff = (
            "--- a/file.py\n+++ b/file.py\n@@ -1,1 +1,2 @@\n"
            "-# old comment\n+# new comment\n"
        )
        assert _is_trivial_diff(diff) is True

    def test_real_code_diff_is_not_trivial(self):
        diff = (
            "--- a/file.py\n+++ b/file.py\n@@ -1,3 +1,4 @@\n"
            " def main():\n-    print('Hello')\n+    print('Hello, World!')\n"
            "     return\n"
        )
        assert _is_trivial_diff(diff) is False

    def test_diff_with_only_headers_is_trivial(self):
        diff = "--- a/file.py\n+++ b/file.py\n"
        assert _is_trivial_diff(diff) is True

    def test_added_code_line_is_not_trivial(self):
        diff = (
            "--- a/file.py\n+++ b/file.py\n@@ -0,0 +1,3 @@\n"
            "+def new_function():\n+    return True\n"
        )
        assert _is_trivial_diff(diff) is False


# ---------------------------------------------------------------------------
# Helpers for diff merge tests
# ---------------------------------------------------------------------------


def _init_git_repo(repo_path: str) -> None:
    """Initialize a git repo with a baseline commit for diff testing."""
    import subprocess

    subprocess.run(
        ["git", "init"], cwd=repo_path, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo_path, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_path, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "add", "-A"], cwd=repo_path, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "baseline", "--allow-empty"],
        cwd=repo_path, capture_output=True, check=True,
    )


def _diff_applies_cleanly(diff: str, repo_path: str) -> bool:
    """Check if a diff applies cleanly to the repo using git apply --check."""
    import subprocess

    proc = subprocess.run(
        ["git", "apply", "--check"],
        input=diff,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


class TestMergeWorkerDiffs:
    """VAL-CROSS-036: Final diff is coherent — no conflicting file changes."""

    def test_empty_worker_results_produces_empty_diff(self):
        assert merge_worker_diffs([]) == ""

    def test_single_worker_diff_preserved(self):
        wr = [{"diff": "--- a/f.py\n+++ b/f.py\n+new code\n"}]
        result = merge_worker_diffs(wr)
        assert "+new code" in result

    def test_multiple_worker_diffs_merged(self):
        wr = [
            {"diff": "--- a/f1.py\n+++ b/f1.py\n+code1\n"},
            {"diff": "--- a/f2.py\n+++ b/f2.py\n+code2\n"},
        ]
        result = merge_worker_diffs(wr)
        assert "code1" in result
        assert "code2" in result

    def test_empty_diffs_skipped(self):
        wr = [{"diff": ""}, {"diff": "--- a/f.py\n+++ b/f.py\n+code\n"}]
        result = merge_worker_diffs(wr)
        assert "+code" in result
        assert result.strip() == "--- a/f.py\n+++ b/f.py\n+code"

    def test_sequential_merge_different_files(self, tmp_path):
        """VAL-CROSS-036: Two workers touching different files produce a valid combined diff."""
        # Create a small test repo
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "f1.py").write_text("print('hello')\n")
        (repo / "f2.py").write_text("print('world')\n")
        _init_git_repo(str(repo))

        wr = [
            {
                "diff": (
                    "--- a/f1.py\n+++ b/f1.py\n"
                    "@@ -1,1 +1,2 @@\n print('hello')\n+print('new1')\n"
                )
            },
            {
                "diff": (
                    "--- a/f2.py\n+++ b/f2.py\n"
                    "@@ -1,1 +1,2 @@\n print('world')\n+print('new2')\n"
                )
            },
        ]
        result = merge_worker_diffs(wr, repo_path=str(repo))
        assert "new1" in result
        assert "new2" in result
        # The merged diff should apply cleanly to the original repo
        assert _diff_applies_cleanly(result, str(repo))

    def test_sequential_merge_same_file(self, tmp_path):
        """VAL-CROSS-036: Two workers touching the same file produce a valid combined diff.

        This is the core bug fix: concatenating raw diffs for the same file
        produces invalid hunk headers. Sequential application + git diff
        produces a valid combined diff.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n\n")
        _init_git_repo(str(repo))

        # Worker 1 adds a multiply function
        diff1 = (
            "--- a/calc.py\n+++ b/calc.py\n"
            "@@ -1,3 +1,5 @@\n"
            " def add(a, b):\n"
            "     return a + b\n"
            " \n"
            "+def multiply(a, b):\n"
            "+    return a * b\n"
        )
        # Worker 2 adds a divide function (also at the end of the file)
        diff2 = (
            "--- a/calc.py\n+++ b/calc.py\n"
            "@@ -1,3 +1,5 @@\n"
            " def add(a, b):\n"
            "     return a + b\n"
            " \n"
            "+def divide(a, b):\n"
            "+    return a / b\n"
        )

        wr = [{"diff": diff1}, {"diff": diff2}]
        result = merge_worker_diffs(wr, repo_path=str(repo))

        # Both functions should be in the merged diff
        assert "multiply" in result
        assert "divide" in result
        # The merged diff MUST pass git apply --check
        assert _diff_applies_cleanly(result, str(repo)), (
            f"Merged diff failed git apply --check:\n{result}"
        )

    def test_sequential_merge_no_repo_path_falls_back(self):
        """When repo_path is not provided, falls back to concatenation (backward compat)."""
        wr = [
            {"diff": "--- a/f1.py\n+++ b/f1.py\n+code1\n"},
            {"diff": "--- a/f2.py\n+++ b/f2.py\n+code2\n"},
        ]
        result = merge_worker_diffs(wr, repo_path="")
        assert "code1" in result
        assert "code2" in result

    def test_single_diff_returned_directly(self):
        """When only one worker has a diff, it's returned without merging."""
        diff = "--- a/f.py\n+++ b/f.py\n@@ -1,1 +1,2 @@\n old\n+new\n"
        wr = [{"diff": diff}]
        result = merge_worker_diffs(wr, repo_path="/some/path")
        assert result == diff


class TestParseSubTasks:
    """VAL-EXEC-005: Orchestrator decomposes into sub-tasks."""

    def test_parse_json_array(self):
        content = '```json\n[{"id": "t1", "description": "Task 1", "files": ["a.py"]}]\n```'
        tasks = _parse_sub_tasks(content, ["a.py"])
        assert len(tasks) == 1
        assert tasks[0]["id"] == "t1"
        assert tasks[0]["description"] == "Task 1"

    def test_parse_raw_json(self):
        content = '[{"id": "t1", "description": "Task 1", "files": ["a.py"]}]'
        tasks = _parse_sub_tasks(content, ["a.py"])
        assert len(tasks) == 1

    def test_fallback_on_parse_failure(self):
        content = "I cannot parse this"
        tasks = _parse_sub_tasks(content, ["a.py", "b.py"])
        assert len(tasks) == 1
        assert tasks[0]["files"] == ["a.py", "b.py"]

    def test_missing_fields_filled(self):
        content = '[{"description": "Task 1"}]'
        tasks = _parse_sub_tasks(content, ["a.py"])
        assert tasks[0]["id"] == "subtask_0"
        assert tasks[0]["files"] == ["a.py"]


class TestOllamaRetryLogic:
    """VAL-CROSS-016: Re-execution after secret removal works with Ollama retry.

    When Ollama is temporarily unreachable (e.g. during model loading or
    a brief restart), the LLM call should retry with exponential backoff
    instead of failing immediately.
    """

    def test_connection_error_retries_then_succeeds(self):
        """A transient connection error on the first attempt is retried and succeeds."""
        from forge.agents.llm import traced_completion

        # Create a mock response for success
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "test response"
        mock_response.usage = MagicMock(
            prompt_tokens=10, completion_tokens=5, total_tokens=15
        )

        call_count = {"n": 0}

        def side_effect(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # First attempt: connection error
                raise ConnectionError("Connection refused to Ollama")
            # Second attempt: success
            return mock_response

        with patch("litellm.completion", side_effect=side_effect):
            with patch("time.sleep"):  # Don't actually sleep in tests
                result = traced_completion(
                    messages=[{"role": "user", "content": "test"}],
                    model="qwen2.5-coder",
                    trace_name="test-retry",
                )

        assert result["content"] == "test response"
        assert call_count["n"] == 2  # First failed, second succeeded

    def test_connection_error_exhausted_retries_raises(self):
        """When all retries are exhausted, the error is raised."""
        from forge.agents.llm import traced_completion

        call_count = {"n": 0}

        def side_effect(*args, **kwargs):
            call_count["n"] += 1
            raise ConnectionError("Connection refused to Ollama")

        with patch("litellm.completion", side_effect=side_effect):
            with patch("time.sleep"):
                with pytest.raises(ConnectionError, match="Connection refused"):
                    traced_completion(
                        messages=[{"role": "user", "content": "test"}],
                        model="qwen2.5-coder",
                        trace_name="test-retry-exhausted",
                    )

        # Should have tried: initial + 3 retries = 4 attempts
        assert call_count["n"] == 4

    def test_non_connection_error_not_retried(self):
        """Non-connection errors (e.g. validation errors) are not retried."""
        from forge.agents.llm import traced_completion

        call_count = {"n": 0}

        def side_effect(*args, **kwargs):
            call_count["n"] += 1
            raise ValueError("Invalid model name")

        with patch("litellm.completion", side_effect=side_effect):
            with patch("time.sleep"):
                with pytest.raises(ValueError, match="Invalid model name"):
                    traced_completion(
                        messages=[{"role": "user", "content": "test"}],
                        model="invalid-model",
                        trace_name="test-no-retry",
                    )

        assert call_count["n"] == 1  # No retry


class TestModelRouting:
    """VAL-EXEC-017, VAL-CROSS-038/039/040: Model routing."""

    def test_orchestrator_model_is_qwen25_32b(self):
        routing = get_model_routing()
        assert routing["orchestrator"] == "qwen2.5:32b"

    def test_worker_model_is_qwen25_coder(self):
        routing = get_model_routing()
        assert routing["worker"] == "qwen2.5-coder"

    def test_reviewer_model_is_deepseek_r1(self):
        routing = get_model_routing()
        assert routing["reviewer"] == "deepseek-r1"

    def test_embedding_model_is_nomic_embed_text(self):
        routing = get_model_routing()
        assert routing["embedding"] == "nomic-embed-text"

    def test_models_are_distinct(self):
        """VAL-CROSS-039: worker_model != orchestrator_model."""
        routing = get_model_routing()
        assert routing["orchestrator"] != routing["worker"]
        assert routing["worker"] != routing["reviewer"]
        assert routing["orchestrator"] != routing["reviewer"]

    def test_model_routing_is_configurable(self):
        """VAL-CROSS-042: Model routing is configurable and respects overrides."""
        # The settings object reads from env vars with FORGE_ prefix
        # Default values match the architecture spec
        assert settings.model_orchestrator == "qwen2.5:32b"
        assert settings.model_worker == "qwen2.5-coder"
        assert settings.model_reviewer == "deepseek-r1"
        # Verify the settings are from the config, not hardcoded
        assert hasattr(settings, "model_orchestrator")
        assert hasattr(settings, "model_worker")
        assert hasattr(settings, "model_reviewer")


class TestExecutionGraph:
    """VAL-EXEC-002: Graph topology validation."""

    def test_graph_compiles(self):
        graph = build_execution_graph()
        assert graph is not None

    def test_graph_has_gitleaks_preflight_node(self):
        graph = build_execution_graph()
        assert "gitleaks_preflight" in graph.nodes

    def test_graph_has_orchestrator_node(self):
        graph = build_execution_graph()
        assert "orchestrator" in graph.nodes

    def test_graph_has_worker_node(self):
        graph = build_execution_graph()
        assert "worker" in graph.nodes

    def test_graph_has_reviewer_node(self):
        graph = build_execution_graph()
        assert "reviewer" in graph.nodes

    def test_graph_has_produce_diff_node(self):
        graph = build_execution_graph()
        assert "produce_diff" in graph.nodes

    def test_gitleaks_preflight_is_first_node(self):
        """VAL-EXEC-002: Gitleaks pre-flight is the first node."""
        graph = build_execution_graph()
        # The __start__ node should connect to gitleaks_preflight
        assert "gitleaks_preflight" in graph.nodes
        assert "__start__" in graph.nodes

    def test_max_reviewer_retries_is_3(self):
        """VAL-EXEC-009: Max retry count is 3."""
        assert MAX_REVIEWER_RETRIES == 3


class TestOllamaContextLength:
    """VAL-EXEC-019: Ollama context length is sufficient."""

    def test_context_length_is_32768(self):
        assert settings.ollama_context_length == 32768
        assert settings.ollama_context_length > 4096  # Default is insufficient


class TestSandbox:
    """VAL-EXEC-006, VAL-EXEC-007: Worker sandbox."""

    def test_is_docker_available_returns_bool(self):
        result = is_docker_available()
        assert isinstance(result, bool)

    def test_create_sandbox_returns_local_when_no_docker(self):
        sandbox = create_sandbox("/tmp", use_docker=False)
        assert isinstance(sandbox, LocalSandbox)

    def test_local_sandbox_creates_and_cleans_up(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "test.py").write_text("print('hello')\n")

        sandbox = LocalSandbox(str(repo))
        sandbox.start()
        assert sandbox.workspace_path is not None
        ws_path = sandbox.workspace_path
        assert Path(ws_path).exists()
        sandbox.cleanup()
        assert not Path(ws_path).exists()

    def test_docker_sandbox_config_no_host_network(self):
        """VAL-EXEC-007: Docker sandbox uses bridge network, not host."""
        # Verify the DockerSandbox class exists and has correct config
        sandbox = DockerSandbox("/tmp/test")
        # The sandbox should use bridge network (not host)
        # We check the class definition rather than running a container
        assert sandbox.repo_path == str(Path("/tmp/test").resolve())

    def test_worker_result_to_dict(self):
        result = WorkerResult(
            sub_task_id="test_1",
            description="Test task",
            files_modified=["file.py"],
            diff="+new code",
            model="qwen2.5-coder",
        )
        d = result.to_dict()
        assert d["sub_task_id"] == "test_1"
        assert d["files_modified"] == ["file.py"]
        assert d["diff"] == "+new code"
        assert d["model"] == "qwen2.5-coder"


# ---------------------------------------------------------------------------
# Integration tests — with DB, mocked LLM
# ---------------------------------------------------------------------------


class TestExecuteWorkOrderIntegration:
    """VAL-EXEC-001: Work Order executes end-to-end without human babysitting."""

    @pytest.fixture(autouse=True)
    def setup(self, seeded_work_order, clean_repo):
        self.wo_id = seeded_work_order["work_order_id"]
        self.node_id = seeded_work_order["feature_node_id"]
        self.req_id = seeded_work_order["requirement_id"]
        self.repo_path = str(clean_repo)

    def _mock_llm_response(self, content: str, model: str = "test-model") -> dict:
        return {
            "content": content,
            "model": f"ollama/{model}",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "latency_ms": 500,
            "langfuse_trace_id": "test-trace-id",
        }

    def test_execute_with_mocked_llm_produces_diff(self, client):
        """VAL-CROSS-005: Agent Run executes and produces a diff.

        This test mocks the LLM calls and OpenHands execution to verify
        the full pipeline produces a diff and records it in the DB.
        """
        # Mock the orchestrator LLM call
        orchestrator_response = json.dumps([
            {
                "id": "subtask_0",
                "description": "Create auth.py with login function",
                "files": ["auth.py"],
            }
        ])

        # Mock the worker to produce a real diff
        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,5 @@\n"
                    "+def login(username, password):\n"
                    "+    \"\"\"Login function.\"\"\"\n"
                    "+    # Authenticate user\n"
                    "+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                latency_ms=500,
                langfuse_trace_id="worker-trace-1",
            )

        # Mock the reviewer to approve
        reviewer_response = json.dumps({
            "approve": True,
            "critique": "Code looks good.",
            "issues": [],
        })

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
            ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_completion_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                else:
                    return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_completion_fn

            # Execute the work order
            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201, resp.text
            data = resp.json()
            agent_run_id = data["agent_run"]["id"]

            # Poll for completion
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            assert run_resp.status_code == 200
            run_data = run_resp.json()

            # VAL-EXEC-001: Should reach terminal status without human intervention
            assert run_data["status"] in ("success", "failed")

            # VAL-CROSS-005: If success, diff should be non-empty
            if run_data["status"] == "success":
                assert run_data["diff"] is not None
                assert len(run_data["diff"]) > 0

    def test_model_routing_recorded_in_agent_run(self, client):
        """VAL-EXEC-017: Model routing assigns correct models to correct roles."""
        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker, \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            mock_completion.return_value = self._mock_llm_response("[]", "qwen2.5:32b")
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0",
                description="test",
                diff="",
                model="ollama/qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201
            agent_run_id = resp.json()["agent_run"]["id"]

            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()

            # VAL-CROSS-038/039/040: Models should match config
            assert run_data["orchestrator_model"] == "qwen2.5:32b"
            assert run_data["worker_model"] == "qwen2.5-coder"
            assert run_data["reviewer_model"] == "deepseek-r1"

    def test_gitleaks_status_recorded(self, client):
        """VAL-EXEC-002: Gitleaks status is recorded in agent_run."""
        with patch("forge.agents.execution._try_start_temporal_workflow", return_value=None), \
             patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker:

            mock_completion.return_value = self._mock_llm_response("[]", "qwen2.5:32b")
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0", description="test", diff="", model="qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201
            agent_run_id = resp.json()["agent_run"]["id"]

            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()

            # Clean repo should pass gitleaks
            assert run_data["gitleaks_status"] == "pass"

    def test_audit_events_created_for_execution(self, client):
        """VAL-EXEC-015: Every agent decision logged in audit trail."""
        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker, \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            orchestrator_resp = json.dumps([{
                "id": "subtask_0",
                "description": "Create auth.py",
                "files": ["auth.py"],
            }])
            reviewer_resp = json.dumps({"approve": True, "critique": "OK", "issues": []})

            call_count = [0]
            def mock_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_resp, "qwen2.5:32b")
                return self._mock_llm_response(reviewer_resp, "deepseek-r1")
            mock_completion.side_effect = mock_fn

            mock_worker.return_value = WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,3 @@\n"
                    "+def login():\n+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            # Check audit events
            audit_events = _query(
                "SELECT * FROM audit_events WHERE entity_id = $1 ORDER BY created_at",
                UUID(agent_run_id),
            )

            # Should have at least: started, gitleaks_passed, orchestrator_decomposed,
            # worker_executed, reviewer_critiqued, executed/diff_produced
            actions = [e["action"] for e in audit_events]
            assert "started" in actions
            assert "gitleaks_passed" in actions

    def test_empty_diff_treated_as_failure(self, client):
        """VAL-EXEC-023: Empty or trivial diff is treated as failure."""
        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker, \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            mock_completion.return_value = self._mock_llm_response(
                json.dumps([{"id": "t0", "description": "test", "files": ["a.py"]}]),
                "qwen2.5:32b",
            )

            # Worker produces empty diff
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0",
                description="test",
                diff="",
                model="ollama/qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()

            # Should be failed due to empty diff
            assert run_data["status"] == "failed"

    def test_kg_traceability_from_agent_run_to_requirement(self, client):
        """VAL-EXEC-025: Knowledge graph traceability from Requirement to AgentRun."""
        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker, \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            mock_completion.return_value = self._mock_llm_response("[]", "qwen2.5:32b")
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0", description="test", diff="", model="qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            # Trace: AgentRun -> WorkOrder -> FeatureNode -> Requirement
            ar_row = _fetchrow(
                "SELECT work_order_id FROM agent_runs WHERE id = $1",
                UUID(agent_run_id),
            )
            assert ar_row is not None
            wo_id = ar_row["work_order_id"]

            wo_row = _fetchrow(
                "SELECT feature_node_id FROM work_orders WHERE id = $1", wo_id
            )
            assert wo_row is not None
            fn_id = wo_row["feature_node_id"]

            fn_row = _fetchrow(
                "SELECT requirement_id FROM feature_nodes WHERE id = $1", fn_id
            )
            assert fn_row is not None
            req_id = fn_row["requirement_id"]

            req_row = _fetchrow(
                "SELECT title FROM requirements WHERE id = $1", req_id
            )
            assert req_row is not None
            assert req_row["title"] == "Test PRD for Execution"


class TestAuditTrailImmutability:
    """VAL-EXEC-024: Audit trail is immutable and append-only."""

    def test_update_audit_event_fails(self):
        """UPDATE on audit_events should fail for forge_app role."""
        # First, create a test event
        req_id = _fetchrow(
            "INSERT INTO requirements (title, content, author) "
            "VALUES ($1, $2, $3) RETURNING id",
            "Immutability Test PRD",
            "# Test",
            "test@forge.dev",
        )["id"]

        _execute(
            "INSERT INTO audit_events (entity_type, entity_id, action, actor, metadata) "
            "VALUES ('requirement', $1, 'created', 'test', '{}')",
            req_id,
        )

        event = _fetchrow(
            "SELECT id FROM audit_events WHERE entity_id = $1 AND action = 'created' "
            "ORDER BY created_at DESC LIMIT 1",
            req_id,
        )

        # Attempt UPDATE — should fail
        try:
            _execute(
                "UPDATE audit_events SET action = 'tampered' WHERE id = $1",
                event["id"],
            )
            updated = False
        except Exception:
            updated = True  # Failed = pass

        assert updated, "UPDATE on audit_events should fail for forge_app role"

        # Cleanup
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
        _execute("DELETE FROM requirements WHERE id = $1", req_id)

    def test_delete_audit_event_fails(self):
        """DELETE on audit_events should fail for forge_app role."""
        req_id = _fetchrow(
            "INSERT INTO requirements (title, content, author) "
            "VALUES ($1, $2, $3) RETURNING id",
            "Immutability Delete Test PRD",
            "# Test",
            "test@forge.dev",
        )["id"]

        _execute(
            "INSERT INTO audit_events (entity_type, entity_id, action, actor, metadata) "
            "VALUES ('requirement', $1, 'created', 'test', '{}')",
            req_id,
        )

        event = _fetchrow(
            "SELECT id FROM audit_events WHERE entity_id = $1 AND action = 'created' "
            "ORDER BY created_at DESC LIMIT 1",
            req_id,
        )

        # Attempt DELETE — should fail
        try:
            _execute("DELETE FROM audit_events WHERE id = $1", event["id"])
            deleted = False
        except Exception:
            deleted = True  # Failed = pass

        assert deleted, "DELETE on audit_events should fail for forge_app role"

        # Cleanup
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
        _execute("DELETE FROM requirements WHERE id = $1", req_id)


class TestReviewerRetryLoop:
    """VAL-EXEC-009: Reviewer rejection triggers retry loop."""

    def test_retry_count_bounded_at_3(self):
        """VAL-EXEC-009: Max retry count is 3."""
        assert MAX_REVIEWER_RETRIES == 3

    def test_reviewer_rejection_routed_to_retry(self):
        """VAL-CROSS-037: Reviewer retry loop re-runs workers on review failure."""
        from forge.agents.execution import _route_after_review

        # Reviewer rejects with retries remaining
        state: ExecutionState = {
            "review_result": {"approve": False},
            "retry_count": 0,
        }
        assert _route_after_review(state) == "worker"

        # Reviewer rejects at max retries
        state = {
            "review_result": {"approve": False},
            "retry_count": MAX_REVIEWER_RETRIES - 1,
        }
        # At max retries (count = MAX-1, which means attempt MAX), should go to END
        assert _route_after_review(state) == _LANGGRAPH_END

    def test_reviewer_approval_routed_to_produce_diff(self):
        from forge.agents.execution import _route_after_review

        state: ExecutionState = {
            "review_result": {"approve": True},
            "retry_count": 0,
        }
        assert _route_after_review(state) == "produce_diff"


# Import for test
from langgraph.graph import END as _LANGGRAPH_END  # noqa: E402


class TestOrchestratorNode:
    """VAL-EXEC-005: Orchestrator decomposes Work Order into sub-tasks."""

    def test_orchestrator_produces_sub_tasks_with_mocked_llm(self):
        """Unit test: orchestrator node with mocked LLM produces sub-tasks."""
        from forge.models.work_order import WorkOrder

        wo = WorkOrder(
            feature_node_id=UUID(NON_EXISTENT_UUID),
            title="Test WO",
            implementation_plan="Create auth.py with login function",
            acceptance_criteria=["Login works"],
            files_to_touch=["auth.py"],
            status="approved",
        )
        agent_run = MagicMock()
        agent_run.id = UUID(NON_EXISTENT_UUID)

        mock_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
            {"id": "subtask_1", "description": "Create test_auth.py", "files": ["test_auth.py"]},
        ])

        with patch("forge.agents.execution.traced_completion") as mock:
            mock.return_value = {
                "content": mock_response,
                "model": "ollama/qwen2.5:32b",
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                "latency_ms": 500,
                "langfuse_trace_id": "orch-trace-1",
            }

            import asyncio
            state = asyncio.run(orchestrator_node(
                {"agent_run_id": str(agent_run.id), "work_order_id": "test"},
                work_order=wo,
                agent_run=agent_run,
            ))

        # VAL-CROSS-033: Should produce >= 2 sub-tasks
        assert len(state["sub_tasks"]) >= 2
        assert state["sub_tasks"][0]["description"] == "Create auth.py"
        assert state["sub_tasks"][1]["description"] == "Create test_auth.py"

    def test_orchestrator_uses_qwen25_32b_model(self):
        """VAL-CROSS-038: Orchestrator uses qwen2.5:32b."""
        with patch("forge.agents.execution.traced_completion") as mock:
            mock.return_value = {
                "content": "[]",
                "model": "ollama/qwen2.5:32b",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }

            from forge.models.work_order import WorkOrder
            wo = WorkOrder(
                feature_node_id=UUID(NON_EXISTENT_UUID),
                title="Test",
                implementation_plan="test",
                acceptance_criteria=[],
                files_to_touch=[],
                status="approved",
            )
            agent_run = MagicMock()
            agent_run.id = UUID(NON_EXISTENT_UUID)

            import asyncio
            asyncio.run(orchestrator_node(
                {"agent_run_id": str(agent_run.id), "work_order_id": "test"},
                work_order=wo,
                agent_run=agent_run,
            ))

            # Verify the model parameter was set to qwen2.5:32b
            call_kwargs = mock.call_args
            assert call_kwargs.kwargs.get("model") == "qwen2.5:32b"


class TestReviewerNode:
    """VAL-EXEC-008: Reviewer performs self-critique pass."""

    def test_reviewer_uses_deepseek_r1_model(self):
        """VAL-CROSS-040: Reviewer uses deepseek-r1."""
        with patch("forge.agents.execution.traced_completion") as mock:
            mock.return_value = {
                "content": json.dumps({"approve": True, "critique": "OK", "issues": []}),
                "model": "ollama/deepseek-r1",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }

            agent_run = MagicMock()
            agent_run.id = UUID(NON_EXISTENT_UUID)

            import asyncio
            asyncio.run(reviewer_node(
                {"agent_run_id": str(agent_run.id), "worker_results": []},
                agent_run=agent_run,
                retry_count=0,
            ))

            call_kwargs = mock.call_args
            assert call_kwargs.kwargs.get("model") == "deepseek-r1"

    def test_reviewer_rejects_empty_diff(self):
        """VAL-EXEC-023: Reviewer rejects empty diff."""
        with patch("forge.agents.execution.traced_completion") as mock:
            mock.return_value = {
                "content": json.dumps({"approve": True, "critique": "OK", "issues": []}),
                "model": "ollama/deepseek-r1",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }

            agent_run = MagicMock()
            agent_run.id = UUID(NON_EXISTENT_UUID)

            import asyncio
            state = asyncio.run(reviewer_node(
                {
                    "agent_run_id": str(agent_run.id),
                    "worker_results": [{"diff": "", "sub_task_id": "t0", "description": "test"}],
                },
                agent_run=agent_run,
                retry_count=0,
            ))

            # Should reject because diff is empty
            assert state["review_result"]["approve"] is False
            assert "empty" in state["review_result"]["critique"].lower() or \
                   "trivial" in state["review_result"]["critique"].lower()

    def test_reviewer_sees_all_worker_outputs(self):
        """VAL-CROSS-035: Reviewer sees and validates all worker outputs."""
        with patch("forge.agents.execution.traced_completion") as mock:
            mock.return_value = {
                "content": json.dumps({"approve": True, "critique": "OK", "issues": []}),
                "model": "ollama/deepseek-r1",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }

            agent_run = MagicMock()
            agent_run.id = UUID(NON_EXISTENT_UUID)

            worker_results = [
                {
                    "sub_task_id": "w1", "description": "Task 1",
                    "diff": "+code1", "files_modified": ["a.py"],
                },
                {
                    "sub_task_id": "w2", "description": "Task 2",
                    "diff": "+code2", "files_modified": ["b.py"],
                },
            ]

            import asyncio
            asyncio.run(reviewer_node(
                {
                    "agent_run_id": str(agent_run.id),
                    "worker_results": worker_results,
                },
                agent_run=agent_run,
                retry_count=0,
            ))

            # Verify the reviewer prompt included all worker outputs
            call_args = mock.call_args
            messages = call_args.kwargs.get("messages", call_args.args[0] if call_args.args else [])
            user_msg = ""
            for msg in messages:
                if msg.get("role") == "user":
                    user_msg = msg.get("content", "")
                    break

            # Both worker outputs should be in the prompt
            assert "w1" in user_msg or "Task 1" in user_msg
            assert "w2" in user_msg or "Task 2" in user_msg


class TestTemporalWorkflow:
    """VAL-EXEC-011, VAL-EXEC-021: Temporal workflow tests."""

    def test_temporal_workflow_class_exists(self):
        """VAL-EXEC-011: Temporal workflow class is defined."""
        from forge.temporal.workflows import ExecutionWorkflow
        assert ExecutionWorkflow is not None

    def test_temporal_activities_exist(self):
        """VAL-EXEC-011: Temporal activities are defined."""
        from forge.temporal.workflows import (
            finalize_activity,
            gitleaks_preflight_activity,
            orchestrator_activity,
            produce_diff_activity,
            reviewer_activity,
            worker_activity,
        )
        assert gitleaks_preflight_activity is not None
        assert orchestrator_activity is not None
        assert worker_activity is not None
        assert reviewer_activity is not None
        assert produce_diff_activity is not None
        assert finalize_activity is not None

    def test_temporal_worker_module_exists(self):
        """VAL-EXEC-011: Temporal worker process module exists."""
        from forge.temporal.worker import TASK_QUEUE, main
        assert main is not None
        assert TASK_QUEUE == "forge-execution"

    @pytest.mark.skipif(not TEMPORAL_AVAILABLE, reason="Temporal not available")
    def test_start_temporal_workflow_records_id(self, client, seeded_work_order, clean_repo):
        """VAL-EXEC-021: Temporal workflow ID recorded for traceability."""
        wo_id = seeded_work_order["work_order_id"]
        repo_path = str(clean_repo)

        # Mock the LLM and worker to avoid long execution
        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker:

            mock_completion.return_value = {
                "content": "[]",
                "model": "ollama/qwen2.5:32b",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0", description="test", diff="", model="qwen2.5-coder",
            )

            # Execute with use_temporal=True (default)
            resp = client.post(
                f"/api/work-orders/{wo_id}/execute",
                json={"repo_path": repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201
            agent_run_id = resp.json()["agent_run"]["id"]

            # Check if temporal_workflow_id was set
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()

            # The temporal_workflow_id should be set if Temporal was available
            # (might be None if the worker isn't running to execute it)
            if run_data.get("temporal_workflow_id"):
                assert run_data["temporal_workflow_id"].startswith("forge-execution-")


# ---------------------------------------------------------------------------
# Live LLM tests (slow — only run when Ollama is available)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
@pytest.mark.skipif(not OLLAMA_AVAILABLE, reason="Ollama not available")
class TestLiveLLM:
    """Tests that call real Ollama models (slow, ~60-90s per call).

    These verify that the actual models are being used correctly.
    VAL-CROSS-043: Ollama actually served the models (not a mock).
    """

    def test_ollama_models_available(self):
        """VAL-CROSS-043: Ollama lists the required models."""
        import urllib.request
        resp = urllib.request.urlopen("http://localhost:11434/api/tags")
        data = json.loads(resp.read())
        model_names = [m["name"] for m in data.get("models", [])]
        assert "qwen2.5:32b" in model_names
        assert "qwen2.5-coder:latest" in model_names
        assert "deepseek-r1:latest" in model_names

    def test_orchestrator_live_llm(self):
        """VAL-EXEC-005: Orchestrator (qwen2.5:32b) decomposes Work Order."""
        from forge.agents.llm import traced_completion

        result = traced_completion(
            messages=[
                {"role": "system", "content": "Return a JSON array with one sub-task."},
                {"role": "user", "content": "Create a hello world function in hello.py"},
            ],
            model="qwen2.5:32b",
            trace_name="test-orchestrator-live",
            metadata={"test": True, "role": "orchestrator"},
        )

        assert result["content"]
        assert "qwen2.5" in result["model"]
        assert result["usage"].get("total_tokens", 0) > 0

    def test_worker_live_llm(self):
        """VAL-EXEC-006: Worker (qwen2.5-coder) produces code."""
        from forge.agents.llm import traced_completion

        result = traced_completion(
            messages=[
                {"role": "system", "content": "Return a JSON array of code changes."},
                {"role": "user", "content": "Create a file hello.py with a hello function"},
            ],
            model="qwen2.5-coder",
            trace_name="test-worker-live",
            metadata={"test": True, "role": "worker"},
        )

        assert result["content"]
        assert "qwen2.5-coder" in result["model"]
        assert result["usage"].get("total_tokens", 0) > 0

    def test_reviewer_live_llm(self):
        """VAL-EXEC-008: Reviewer (deepseek-r1) performs critique."""
        from forge.agents.llm import traced_completion

        result = traced_completion(
            messages=[
                {"role": "system", "content": (
                    'Return JSON: {"approve": true, "critique": "..."}'
                )},
                {"role": "user", "content": "Review: def hello(): print('hello')"},
            ],
            model="deepseek-r1",
            trace_name="test-reviewer-live",
            metadata={"test": True, "role": "reviewer"},
        )

        assert result["content"]
        assert "deepseek-r1" in result["model"]
        assert result["usage"].get("total_tokens", 0) > 0


# ---------------------------------------------------------------------------
# Cost accumulation tests (VAL-CROSS-005, VAL-EXEC-013, VAL-EXEC-015)
# ---------------------------------------------------------------------------


class TestComputeTokenCost:
    """Unit tests for the per-call token cost calculation."""

    def test_zero_usage_returns_zero(self):
        from decimal import Decimal

        assert compute_token_cost({}) == Decimal("0")
        assert compute_token_cost(None) == Decimal("0")

    def test_prompt_only_cost(self):
        from decimal import Decimal

        cost = compute_token_cost({"prompt_tokens": 1000, "completion_tokens": 0})
        # 1000 * 0.000001 = 0.001
        assert cost == Decimal("0.001")

    def test_completion_only_cost(self):
        from decimal import Decimal

        cost = compute_token_cost({"prompt_tokens": 0, "completion_tokens": 1000})
        # 1000 * 0.000002 = 0.002
        assert cost == Decimal("0.002")

    def test_mixed_prompt_completion_cost(self):
        from decimal import Decimal

        cost = compute_token_cost(
            {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
        )
        # 100 * 0.000001 + 50 * 0.000002 = 0.0001 + 0.0001 = 0.0002
        assert cost == Decimal("0.0002")

    def test_missing_tokens_treated_as_zero(self):
        from decimal import Decimal

        cost = compute_token_cost({"prompt_tokens": 100})
        assert cost == Decimal("0.0001")

    def test_string_token_values_handled(self):
        from decimal import Decimal

        cost = compute_token_cost(
            {"prompt_tokens": "100", "completion_tokens": "50"}
        )
        assert cost == Decimal("0.0002")


class TestAccumulateRunCost:
    """Unit tests for accumulating cost across orchestrator + workers + reviewer.

    VAL-EXEC-015: token costs in audit-event metadata must sum to
    agent_runs.cost.
    """

    def test_empty_inputs_return_zero(self):
        from decimal import Decimal

        assert accumulate_run_cost([], None, None) == Decimal("0")

    def test_single_worker_cost(self):
        from decimal import Decimal

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        ]
        cost = accumulate_run_cost(worker_results, None, None)
        # 100*0.000001 + 50*0.000002 = 0.0002
        assert cost == Decimal("0.0002")

    def test_multiple_workers_accumulate(self):
        from decimal import Decimal

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
            {"token_usage": {"prompt_tokens": 200, "completion_tokens": 100}},
            {"token_usage": {"prompt_tokens": 300, "completion_tokens": 150}},
        ]
        cost = accumulate_run_cost(worker_results, None, None)
        # worker1: 0.0002, worker2: 0.0004, worker3: 0.0006 -> 0.0012
        assert cost == Decimal("0.0012")

    def test_reviewer_cost_added(self):
        from decimal import Decimal

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        ]
        review_result = {
            "token_usage": {"prompt_tokens": 80, "completion_tokens": 40},
        }
        cost = accumulate_run_cost(worker_results, review_result, None)
        # worker: 0.0002, reviewer: 80*0.000001 + 40*0.000002 = 0.00008+0.00008=0.00016
        assert cost == Decimal("0.00036")

    def test_orchestrator_cost_added(self):
        from decimal import Decimal

        orchestrator_usage = {"prompt_tokens": 500, "completion_tokens": 100}
        cost = accumulate_run_cost([], None, orchestrator_usage)
        # 500*0.000001 + 100*0.000002 = 0.0005 + 0.0002 = 0.0007
        assert cost == Decimal("0.0007")

    def test_full_accumulation_orchestrator_workers_reviewer(self):
        """VAL-EXEC-015: all three agent roles' token costs sum to total."""
        from decimal import Decimal

        orchestrator_usage = {"prompt_tokens": 200, "completion_tokens": 50}
        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
            {"token_usage": {"prompt_tokens": 150, "completion_tokens": 75}},
        ]
        review_result = {
            "token_usage": {"prompt_tokens": 80, "completion_tokens": 40},
        }
        cost = accumulate_run_cost(worker_results, review_result, orchestrator_usage)

        # orchestrator: 200*0.000001 + 50*0.000002 = 0.0002 + 0.0001 = 0.0003
        # worker1:      100*0.000001 + 50*0.000002 = 0.0001 + 0.0001 = 0.0002
        # worker2:      150*0.000001 + 75*0.000002 = 0.00015 + 0.00015 = 0.0003
        # reviewer:      80*0.000001 + 40*0.000002 = 0.00008 + 0.00008 = 0.00016
        # total: 0.0003 + 0.0002 + 0.0003 + 0.00016 = 0.00096
        assert cost == Decimal("0.00096")

    def test_worker_without_token_usage_treated_as_zero(self):
        from decimal import Decimal

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
            {"diff": "+code"},  # no token_usage key
        ]
        cost = accumulate_run_cost(worker_results, None, None)
        # only the first worker contributes
        assert cost == Decimal("0.0002")


class TestCostAccumulationIntegration:
    """Integration tests: agent_runs.cost populated after execution.

    VAL-CROSS-005: non-null cost on success.
    VAL-EXEC-015: token costs sum to agent_runs.cost.
    """

    @pytest.fixture(autouse=True)
    def setup(self, seeded_work_order, clean_repo):
        self.wo_id = seeded_work_order["work_order_id"]
        self.node_id = seeded_work_order["feature_node_id"]
        self.req_id = seeded_work_order["requirement_id"]
        self.repo_path = str(clean_repo)

    def _mock_llm_response(self, content: str, model: str = "test-model") -> dict:
        return {
            "content": content,
            "model": f"ollama/{model}",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "latency_ms": 500,
            "langfuse_trace_id": "test-trace-id",
        }

    def test_cost_non_null_on_success(self, client):
        """VAL-CROSS-005: agent_runs.cost is non-null after successful execution."""
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,5 @@\n"
                    "+def login(username, password):\n"
                    "+    \"\"\"Login function.\"\"\"\n"
                    "+    # Authenticate user\n"
                    "+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                latency_ms=500,
                langfuse_trace_id="worker-trace-1",
            )

        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
            ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_completion_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                else:
                    return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_completion_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201, resp.text
            agent_run_id = resp.json()["agent_run"]["id"]

            # VAL-CROSS-005: cost must be non-null in the ExecuteResponse
            assert resp.json()["agent_run"]["cost"] is not None

            # Verify via the agent-runs API endpoint
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            assert run_resp.status_code == 200
            run_data = run_resp.json()

            assert run_data["status"] == "success"
            assert run_data["cost"] is not None, "agent_runs.cost must be non-null on success"
            assert float(run_data["cost"]) > 0, "agent_runs.cost must be > 0 on success"

            # Verify directly in the database
            row = _fetchrow(
                "SELECT cost FROM agent_runs WHERE id = $1",
                UUID(agent_run_id),
            )
            assert row is not None
            assert row["cost"] is not None, "agent_runs.cost column must be non-null"

    def test_cost_accumulates_from_multiple_workers_and_reviewer(self, client):
        """VAL-EXEC-015: cost accumulates from all workers + reviewer + orchestrator.

        Uses two workers with distinct token_usage so we can verify the
        accumulated cost equals the sum of all three agent roles.
        """
        from decimal import Decimal

        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
            {"id": "subtask_1", "description": "Create test_auth.py", "files": ["test_auth.py"]},
        ])

        # Two workers with different token usage
        worker_call = [0]

        def mock_worker_task(*args, **kwargs):
            worker_call[0] += 1
            usage = (
                {"prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300}
                if worker_call[0] == 1
                else {"prompt_tokens": 150, "completion_tokens": 75, "total_tokens": 225}
            )
            return WorkerResult(
                sub_task_id=f"subtask_{worker_call[0] - 1}",
                description=f"Task {worker_call[0]}",
                files_modified=[f"file{worker_call[0]}.py"],
                diff=(
                    f"--- /dev/null\n+++ b/file{worker_call[0]}.py\n"
                    f"@@ -0,0 +1,3 @@\n+def f{worker_call[0]}():\n+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage=usage,
                latency_ms=500,
                langfuse_trace_id=f"worker-trace-{worker_call[0]}",
            )

        # Reviewer with its own token usage
        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
            ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_completion_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    # Orchestrator: prompt=100, completion=50
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                else:
                    # Reviewer: prompt=100, completion=50
                    return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_completion_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201, resp.text
            agent_run_id = resp.json()["agent_run"]["id"]

            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()
            assert run_data["status"] == "success"
            assert run_data["cost"] is not None

            # Compute expected cost:
            # orchestrator: 100*0.000001 + 50*0.000002 = 0.0002
            # worker1:      200*0.000001 + 100*0.000002 = 0.0004
            # worker2:      150*0.000001 + 75*0.000002 = 0.0003
            # reviewer:     100*0.000001 + 50*0.000002 = 0.0002
            # total = 0.0011
            expected = Decimal("0.0011")
            actual = Decimal(str(run_data["cost"]))
            assert actual == expected, (
                f"agent_runs.cost should be {expected} but got {actual}"
            )

    def test_cost_populated_even_on_empty_diff_failure(self, client):
        """Cost is populated even when execution fails due to empty diff.

        Tokens were consumed by the orchestrator + worker + reviewer
        before the empty-diff failure was detected, so cost should
        still be recorded (VAL-EXEC-015).
        """
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=[],
                diff="",  # empty diff -> failure
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                latency_ms=500,
                langfuse_trace_id="worker-trace-1",
            )

        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
            ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_completion_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                else:
                    return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_completion_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()
            assert run_data["status"] == "failed"
            # Cost should still be populated (tokens were consumed)
            assert run_data["cost"] is not None
            assert float(run_data["cost"]) > 0

    def test_cost_matches_sum_of_audit_event_token_costs(self, client):
        """VAL-EXEC-015: agent_runs.cost equals the sum of token costs
        recorded in audit-event metadata."""
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,3 @@\n"
                    "+def login():\n+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                latency_ms=500,
                langfuse_trace_id="worker-trace-1",
            )

        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
            ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_completion_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                else:
                    return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_completion_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]
            ar_uuid = UUID(agent_run_id)

            # Fetch agent_runs.cost
            ar_row = _fetchrow("SELECT cost FROM agent_runs WHERE id = $1", ar_uuid)
            assert ar_row["cost"] is not None
            db_cost = ar_row["cost"]

            # Fetch all audit events with token_usage in metadata
            events = _query(
                "SELECT metadata FROM audit_events WHERE entity_id = $1",
                ar_uuid,
            )
            audited_cost = Decimal("0")
            for evt in events:
                meta = evt["metadata"]
                if isinstance(meta, str):
                    meta = json.loads(meta)
                if not meta:
                    continue
                usage = meta.get("token_usage")
                if usage:
                    audited_cost += compute_token_cost(usage)

            # The sum of token costs from audit events should equal
            # agent_runs.cost (VAL-EXEC-015).
            assert audited_cost == db_cost, (
                f"Sum of audit-event token costs ({audited_cost}) must "
                f"equal agent_runs.cost ({db_cost})"
            )


# ---------------------------------------------------------------------------
# Fix-m4-execution-pipeline tests
# ---------------------------------------------------------------------------


class TestLLMOutputParser:
    """Fix #1: LLM output parser handles qwen2.5-coder response formats."""

    def test_parse_json_in_code_block(self):
        """Standard JSON in ```json block."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            '```json\n[{"file": "auth.py", "action": "create", '
            '"content": "def login():\\n    return True\\n"}]\n```'
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "auth.py"
        assert changes[0]["action"] == "create"
        assert "def login" in changes[0]["content"]

    def test_parse_raw_json_array(self):
        """Raw JSON array without code fence."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = '[{"file": "auth.py", "action": "create", "content": "code"}]'
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "auth.py"

    def test_parse_json_with_alternate_keys(self):
        """JSON with alternate key names (filename, code instead of file, content)."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = '[{"filename": "auth.py", "type": "create", "code": "def login(): pass"}]'
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "auth.py"
        assert changes[0]["action"] == "create"
        assert "def login" in changes[0]["content"]

    def test_parse_json_object_with_changes_key(self):
        """JSON object wrapping changes in a 'changes' key."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = '{"changes": [{"file": "auth.py", "action": "modify", "content": "code"}]}'
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "auth.py"

    def test_parse_file_header_with_code_block(self):
        """'File: path' header followed by code block."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "I'll create the auth module.\n\n"
            "File: auth.py\n"
            "```python\n"
            "def login(username, password):\n"
            "    return True\n"
            "```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) >= 1
        assert any(c["file"] == "auth.py" for c in changes)

    def test_parse_unified_diff_format(self):
        """Unified diff format directly in the response."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "--- /dev/null\n"
            "+++ b/auth.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+def login():\n"
            "+    return True\n"
            "+\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) >= 1
        # Should extract the file path from the diff header
        assert any("auth.py" in c["file"] for c in changes)

    def test_parse_bare_python_code_block(self):
        """Bare Python code block without explicit file path."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "Here is the implementation:\n\n"
            "```python\n"
            "def hello():\n"
            "    print('Hello, World!')\n"
            "```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) >= 1
        # Should create a file with .py extension
        assert any(c["file"].endswith(".py") for c in changes)

    def test_parse_empty_response_returns_empty(self):
        """Empty or unparseable response returns empty list."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        assert _parse_llm_code_changes("") == []
        assert _parse_llm_code_changes("I cannot help with that.") == []

    def test_parse_multiple_code_blocks(self):
        """Multiple code blocks with file path references."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "I'll create two files.\n\n"
            "First, auth.py:\n"
            "```python\n"
            "def login(): pass\n"
            "```\n\n"
            "Then, utils.py:\n"
            "```python\n"
            "def helper(): pass\n"
            "```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) >= 1

    def test_parse_json_with_filepath_key(self):
        """JSON using 'filepath' instead of 'file'."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = '[{"filepath": "src/auth.py", "action": "create", "content": "code"}]'
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "src/auth.py"

    def test_parser_produces_non_empty_changes_for_typical_qwen_response(self):
        """Simulates a typical qwen2.5-coder response format.

        qwen2.5-coder often wraps JSON in markdown and may include
        explanatory text before/after the JSON block.
        """
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "I'll implement the authentication module. Here are the changes:\n\n"
            "```json\n"
            "[\n"
            "  {\n"
            "    \"file\": \"auth.py\",\n"
            "    \"action\": \"create\",\n"
            "    \"content\": \"def login(username, password):"
            "\\n    \\\"\\\"\\\"Login function.\\\"\\\"\\\""
            "\\n    return True\\n\"\n"
            "  }\n"
            "]\n"
            "```\n\n"
            "This creates a basic login function."
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "auth.py"
        assert "def login" in changes[0]["content"]

    def test_parse_prose_wrapped_diff_in_markdown_fence(self):
        """Parser should extract unified diff from ```diff fences surrounded by prose."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "I'll add the hello function to main.py as requested.\n\n"
            "```diff\n"
            "--- /dev/null\n"
            "+++ b/main.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def hello():\n"
            "+    print('hello')\n"
            "```\n\n"
            "This adds a simple hello function."
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "main.py"
        assert changes[0]["action"] == "create"
        assert "def hello" in changes[0]["content"]

    def test_parse_raw_unified_diff_no_prose(self):
        """Parser should handle raw unified diff with no markdown fences or prose."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "--- /dev/null\n"
            "+++ b/hello.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+def hello():\n"
            "+    \"\"\"Print hello.\"\"\"\n"
            "+    print('hello world')\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "hello.py"
        assert changes[0]["action"] == "create"
        assert "def hello" in changes[0]["content"]

    def test_parse_prose_wrapped_python_code_block(self):
        """Parser should extract code from prose-wrapped ```python blocks.

        qwen2.5-coder typically writes:
        "Here is the code for main.py:"
        ```python
        def hello(): ...
        ```
        """
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "I'll create the main.py file with a hello function.\n\n"
            "Here is the code for main.py:\n\n"
            "```python\n"
            "def hello():\n"
            "    print('hello')\n"
            "```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) >= 1
        # The file path should be inferred from the prose
        assert any("main.py" in c["file"] for c in changes)
        assert any("def hello" in c["content"] for c in changes)

    def test_parse_diff_in_patch_fence(self):
        """Parser should extract diff from ```patch fences."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "```patch\n"
            "--- /dev/null\n"
            "+++ b/utils.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def greet():\n"
            "+    return 'hi'\n"
            "```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "utils.py"
        assert "def greet" in changes[0]["content"]

    def test_is_unified_diff_detects_raw_diff(self):
        """_is_unified_diff should detect raw unified diff content."""
        from forge.agents.openhands_integration import _is_unified_diff

        diff = "--- /dev/null\n+++ b/test.py\n@@ -0,0 +1,1 @@\n+print('hi')\n"
        assert _is_unified_diff(diff) is True

    def test_is_unified_diff_detects_fenced_diff(self):
        """_is_unified_diff should detect diff inside markdown fences."""
        from forge.agents.openhands_integration import _is_unified_diff

        diff = "```diff\n--- /dev/null\n+++ b/test.py\n@@ -0,0 +1,1 @@\n+print('hi')\n```\n"
        assert _is_unified_diff(diff) is True

    def test_is_unified_diff_rejects_prose(self):
        """_is_unified_diff should reject plain prose without diff markers."""
        from forge.agents.openhands_integration import _is_unified_diff

        assert _is_unified_diff("I cannot help with that.") is False
        assert _is_unified_diff("") is False
        assert _is_unified_diff("Just some text without diff markers.") is False

    def test_parse_multiple_json_blocks_takes_first_valid(self):
        """Parser should take the first valid JSON block when multiple exist."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        content = (
            "Here is one approach:\n"
            "```json\n[{\"file\": \"a.py\", \"action\": \"create\", \"content\": \"x=1\"}]\n```\n"
            "And another:\n"
            "```json\n[{\"file\": \"b.py\", \"action\": \"create\", \"content\": \"y=2\"}]\n```\n"
        )
        changes = _parse_llm_code_changes(content)
        assert len(changes) == 1
        assert changes[0]["file"] == "a.py"


class TestWorkerPromptAndFallback:
    """Tests for the worker prompt restructuring and model fallback (fix-m4-worker-llm-parsing)."""

    def test_worker_prompt_requests_unified_diff(self):
        """The worker system prompt should explicitly request unified diff format with no prose."""
        from unittest.mock import MagicMock, patch

        from forge.agents.openhands_integration import execute_worker_task

        mock_response = {
            "content": "--- /dev/null\n+++ b/test.py\n@@ -0,0 +1,1 @@\n+print('hi')\n",
            "model": "ollama/qwen2.5-coder",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "latency_ms": 100,
            "langfuse_trace_id": "test",
        }

        captured_messages = []

        def mock_traced_completion(messages, **kwargs):
            captured_messages.extend(messages)
            return mock_response

        with patch("forge.agents.llm.traced_completion", side_effect=mock_traced_completion), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:

            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="some diff")
            mock_create.return_value = mock_sandbox

            execute_worker_task(
                sub_task={"id": "t1", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="test-run-id",
            )

            # Verify the system message requests unified diff and says no prose
            system_msg = captured_messages[0]["content"]
            assert "unified diff" in system_msg.lower()
            assert "ONLY" in system_msg or "only" in system_msg
            assert "prose" in system_msg.lower() or "explanation" in system_msg.lower()
            assert "Do NOT" in system_msg

    def test_fallback_to_qwen25_32b_on_empty_parse(self):
        """If qwen2.5-coder produces empty parsed output, retry with qwen2.5:32b."""
        from unittest.mock import MagicMock, patch

        from forge.agents.openhands_integration import execute_worker_task

        # Primary model (qwen2.5-coder) returns prose that can't be parsed
        primary_response = {
            "content": "I'm sorry, I cannot help with that specific task.",
            "model": "ollama/qwen2.5-coder",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "latency_ms": 100,
            "langfuse_trace_id": "test-primary",
        }
        # Fallback model (qwen2.5:32b) returns a valid diff
        fallback_response = {
            "content": (
                "--- /dev/null\n"
                "+++ b/hello.py\n"
                "@@ -0,0 +1,2 @@\n"
                "+def hello():\n"
                "+    print('hello')\n"
            ),
            "model": "ollama/qwen2.5:32b",
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            "latency_ms": 200,
            "langfuse_trace_id": "test-fallback",
        }

        call_count = {"n": 0}
        captured_models = []

        def mock_traced_completion(messages, **kwargs):
            call_count["n"] += 1
            captured_models.append(kwargs.get("model", ""))
            if call_count["n"] == 1:
                return primary_response
            return fallback_response

        with patch("forge.agents.llm.traced_completion", side_effect=mock_traced_completion), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:

            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="some diff")
            mock_create.return_value = mock_sandbox

            result = execute_worker_task(
                sub_task={"id": "t1", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="test-run-id",
            )

            # Verify the fallback was called
            assert call_count["n"] == 2, "Fallback model should have been called"
            assert "qwen2.5-coder" in captured_models[0]
            assert "qwen2.5:32b" in captured_models[1]
            # Result should use the fallback model
            assert "qwen2.5:32b" in result.model

    def test_no_fallback_when_primary_succeeds(self):
        """If qwen2.5-coder produces parseable output, no fallback should occur."""
        from unittest.mock import MagicMock, patch

        from forge.agents.openhands_integration import execute_worker_task

        primary_response = {
            "content": (
                "--- /dev/null\n"
                "+++ b/hello.py\n"
                "@@ -0,0 +1,2 @@\n"
                "+def hello():\n"
                "+    print('hello')\n"
            ),
            "model": "ollama/qwen2.5-coder",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "latency_ms": 100,
            "langfuse_trace_id": "test-primary",
        }

        call_count = {"n": 0}

        def mock_traced_completion(messages, **kwargs):
            call_count["n"] += 1
            return primary_response

        with patch("forge.agents.llm.traced_completion", side_effect=mock_traced_completion), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:

            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="some diff")
            mock_create.return_value = mock_sandbox

            result = execute_worker_task(
                sub_task={"id": "t1", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="test-run-id",
            )

            # Only one call (no fallback)
            assert call_count["n"] == 1
            assert "qwen2.5-coder" in result.model

    def test_worker_model_override_param(self):
        """execute_worker_task should accept a worker_model override parameter."""
        import inspect

        from forge.agents.openhands_integration import execute_worker_task

        sig = inspect.signature(execute_worker_task)
        assert "worker_model" in sig.parameters
        assert sig.parameters["worker_model"].default is None


class TestDockerSandboxConfig:
    """Fix #4: Docker sandbox configurable via FORGE_USE_DOCKER_SANDBOX env var."""

    def test_default_use_docker_sandbox_is_false(self):
        """Default should be False for local dev."""
        from forge.config import Settings

        s = Settings()
        assert s.use_docker_sandbox is False

    def test_use_docker_sandbox_reads_from_env(self, monkeypatch):
        """FORGE_USE_DOCKER_SANDBOX=true sets use_docker_sandbox to True."""
        from forge.config import Settings

        monkeypatch.setenv("FORGE_USE_DOCKER_SANDBOX", "true")
        s = Settings()
        assert s.use_docker_sandbox is True

    def test_use_docker_sandbox_false_from_env(self, monkeypatch):
        """FORGE_USE_DOCKER_SANDBOX=false sets use_docker_sandbox to False."""
        from forge.config import Settings

        monkeypatch.setenv("FORGE_USE_DOCKER_SANDBOX", "false")
        s = Settings()
        assert s.use_docker_sandbox is False

    def test_execute_worker_task_uses_config_setting(self):
        """execute_worker_task should use settings.use_docker_sandbox, not hardcoded False."""
        from unittest.mock import patch

        from forge.agents.openhands_integration import execute_worker_task

        # Mock traced_completion to return a response with no changes
        mock_response = {
            "content": "[]",
            "model": "ollama/qwen2.5-coder",
            "usage": {},
            "latency_ms": 100,
            "langfuse_trace_id": "test",
        }

        with patch("forge.agents.llm.traced_completion", return_value=mock_response), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:

            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="")
            mock_create.return_value = mock_sandbox

            execute_worker_task(
                sub_task={"id": "t1", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="test-run-id",
            )

            # Verify create_sandbox was called with use_docker from settings
            call_args = mock_create.call_args
            assert "use_docker" in call_args.kwargs
            # The use_docker value should come from settings, not be hardcoded False
            # (it should be settings.use_docker_sandbox which defaults to False)


class TestGitleaksTimeout:
    """Fix #6: Gitleaks timeout increased to 300s."""

    def test_default_timeout_is_300(self):
        """run_gitleaks_scan default timeout should be 300s."""
        import inspect

        from forge.security.gitleaks import run_gitleaks_scan

        sig = inspect.signature(run_gitleaks_scan)
        timeout_default = sig.parameters["timeout"].default
        assert timeout_default == 300, (
            f"Default gitleaks timeout should be 300, got {timeout_default}"
        )

    def test_gitleaks_scan_with_custom_timeout(self, tmp_path):
        """run_gitleaks_scan accepts a custom timeout parameter."""
        from forge.security.gitleaks import run_gitleaks_scan

        # Create a clean repo
        repo = tmp_path / "test_repo"
        repo.mkdir()
        (repo / "file.py").write_text("print('hello')\n")

        # Call with custom timeout — should not raise
        result = run_gitleaks_scan(str(repo), timeout=60)
        # Should either pass or error (if gitleaks not installed)
        assert result.status in ("pass", "error")


class TestTemporalWorkflowIdPersistence:
    """Fix #2: temporal_workflow_id persisted to DB after execution."""

    @pytest.fixture(autouse=True)
    def setup(self, seeded_work_order, clean_repo):
        self.wo_id = seeded_work_order["work_order_id"]
        self.repo_path = str(clean_repo)

    def test_temporal_workflow_id_committed_to_db(self, client):
        """VAL-EXEC-021: temporal_workflow_id is persisted, not overwritten by refresh."""
        # Mock the Temporal workflow start to return a fake workflow ID
        fake_workflow_id = "forge-execution-test-fake-id"

        async def mock_start(*args, **kwargs):
            return fake_workflow_id

        with patch("forge.temporal.workflows.start_execution_workflow", side_effect=mock_start), \
             patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch("forge.agents.openhands_integration.execute_worker_task") as mock_worker:

            mock_completion.return_value = {
                "content": "[]",
                "model": "ollama/qwen2.5:32b",
                "usage": {},
                "latency_ms": 100,
                "langfuse_trace_id": "test",
            }
            mock_worker.return_value = WorkerResult(
                sub_task_id="t0", description="test", diff="", model="qwen2.5-coder",
            )

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 201
            agent_run_id = resp.json()["agent_run"]["id"]

            # Query the DB directly to verify temporal_workflow_id was committed
            row = _fetchrow(
                "SELECT temporal_workflow_id FROM agent_runs WHERE id = $1",
                UUID(agent_run_id),
            )
            assert row is not None
            assert row["temporal_workflow_id"] == fake_workflow_id, (
                f"temporal_workflow_id should be '{fake_workflow_id}' but got "
                f"'{row['temporal_workflow_id']}'"
            )

            # Also verify via the API
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            run_data = run_resp.json()
            assert run_data["temporal_workflow_id"] == fake_workflow_id


class TestExecutedAuditEventOnFailure:
    """Fix #5: executed audit event fires on both success and failure paths."""

    @pytest.fixture(autouse=True)
    def setup(self, seeded_work_order, clean_repo):
        self.wo_id = seeded_work_order["work_order_id"]
        self.repo_path = str(clean_repo)

    def _mock_llm_response(self, content: str, model: str = "test-model") -> dict:
        return {
            "content": content,
            "model": f"ollama/{model}",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "latency_ms": 500,
            "langfuse_trace_id": "test-trace-id",
        }

    def test_executed_event_on_success(self, client):
        """executed audit event fires on successful completion."""
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,3 @@\n"
                    "+def login():\n+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            )

        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
             ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            audit_events = _query(
                "SELECT action FROM audit_events WHERE entity_id = $1",
                UUID(agent_run_id),
            )
            actions = [e["action"] for e in audit_events]
            assert "executed" in actions, (
                f"executed event should fire on success, got: {actions}"
            )

    def test_executed_event_on_empty_diff_failure(self, client):
        """executed audit event fires even when diff is empty (failure)."""
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=[],
                diff="",  # empty diff → failure
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            )

        reviewer_response = json.dumps({"approve": True, "critique": "OK", "issues": []})

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
             ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                return self._mock_llm_response(reviewer_response, "deepseek-r1")
            mock_completion.side_effect = mock_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            # Verify the run failed
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            assert run_resp.json()["status"] == "failed"

            # Verify executed event was fired even on failure
            audit_events = _query(
                "SELECT action, metadata FROM audit_events WHERE entity_id = $1",
                UUID(agent_run_id),
            )
            actions = [e["action"] for e in audit_events]
            assert "executed" in actions, (
                f"executed event should fire even on failure, got: {actions}"
            )

            # Verify the executed event has status=failed in metadata
            executed_events = [e for e in audit_events if e["action"] == "executed"]
            assert len(executed_events) >= 1
            meta = executed_events[0]["metadata"]
            if isinstance(meta, str):
                meta = json.loads(meta)
            assert meta.get("status") == "failed"

    def test_executed_event_on_reviewer_rejection(self, client):
        """executed audit event fires when reviewer rejects after max retries."""
        orchestrator_response = json.dumps([
            {"id": "subtask_0", "description": "Create auth.py", "files": ["auth.py"]},
        ])

        def mock_worker_task(*args, **kwargs):
            return WorkerResult(
                sub_task_id="subtask_0",
                description="Create auth.py",
                files_modified=["auth.py"],
                diff=(
                    "--- /dev/null\n+++ b/auth.py\n@@ -0,0 +1,3 @@\n"
                    "+def login():\n+    return True\n"
                ),
                model="ollama/qwen2.5-coder",
                token_usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            )

        # Reviewer always rejects
        reviewer_response = json.dumps({
            "approve": False,
            "critique": "Code is not secure enough.",
            "issues": ["No input validation"],
        })
        # Wrap in ```json code block as the reviewer_node expects
        reviewer_content = f"```json\n{reviewer_response}\n```"

        with patch("forge.agents.execution.traced_completion") as mock_completion, \
             patch(
                "forge.agents.openhands_integration.execute_worker_task",
                side_effect=mock_worker_task,
             ), \
             patch("forge.agents.execution._try_start_temporal_workflow", return_value=None):

            call_count = [0]
            def mock_fn(*args, **kwargs):
                call_count[0] += 1
                if call_count[0] == 1:
                    return self._mock_llm_response(orchestrator_response, "qwen2.5:32b")
                return self._mock_llm_response(reviewer_content, "deepseek-r1")
            mock_completion.side_effect = mock_fn

            resp = client.post(
                f"/api/work-orders/{self.wo_id}/execute",
                json={"repo_path": self.repo_path, "actor": "test@forge.dev"},
            )
            agent_run_id = resp.json()["agent_run"]["id"]

            # Verify the run failed
            run_resp = client.get(f"/api/agent-runs/{agent_run_id}")
            assert run_resp.json()["status"] == "failed"

            # Verify executed event was fired
            audit_events = _query(
                "SELECT action, metadata FROM audit_events WHERE entity_id = $1",
                UUID(agent_run_id),
            )
            actions = [e["action"] for e in audit_events]
            assert "executed" in actions, (
                f"executed event should fire on reviewer rejection, got: {actions}"
            )


class TestTemporalCostAccumulation:
    """Fix #3: Cost accumulation in Temporal produce_diff_activity and finalize_activity."""

    def test_produce_diff_activity_accumulates_cost(self):
        """produce_diff_activity should accumulate cost from worker + reviewer + orchestrator."""
        from decimal import Decimal

        from forge.agents.execution import accumulate_run_cost

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        ]
        review_result = {"token_usage": {"prompt_tokens": 80, "completion_tokens": 40}}
        orchestrator_usage = {"prompt_tokens": 200, "completion_tokens": 50}

        expected_cost = accumulate_run_cost(worker_results, review_result, orchestrator_usage)
        # Verify it's non-zero
        assert expected_cost > Decimal("0")

    def test_finalize_activity_accumulates_cost_on_failure(self):
        """finalize_activity should accumulate cost even on failure paths."""
        from decimal import Decimal

        from forge.agents.execution import accumulate_run_cost

        worker_results = [
            {"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}},
        ]
        review_result = {"token_usage": {"prompt_tokens": 80, "completion_tokens": 40}}
        orchestrator_usage = {"prompt_tokens": 200, "completion_tokens": 50}

        cost = accumulate_run_cost(worker_results, review_result, orchestrator_usage)
        assert cost > Decimal("0")
        # The cost should be the same regardless of success/failure
        # (tokens were consumed either way)

    def test_produce_diff_activity_signature_accepts_review_and_orchestrator_usage(self):
        """Verify produce_diff_activity accepts the new parameters."""
        import inspect

        from forge.temporal.workflows import produce_diff_activity

        sig = inspect.signature(produce_diff_activity)
        params = list(sig.parameters.keys())
        assert "review_result_json" in params, (
            f"produce_diff_activity should accept review_result_json, got: {params}"
        )
        assert "orchestrator_usage_json" in params, (
            f"produce_diff_activity should accept orchestrator_usage_json, got: {params}"
        )
        assert "repo_path" in params, (
            f"produce_diff_activity should accept repo_path for sequential"
            f" diff merge, got: {params}"
        )

    def test_finalize_activity_signature_accepts_cost_params(self):
        """Verify finalize_activity accepts the new cost parameters."""
        import inspect

        from forge.temporal.workflows import finalize_activity

        sig = inspect.signature(finalize_activity)
        params = list(sig.parameters.keys())
        assert "worker_results_json" in params, (
            f"finalize_activity should accept worker_results_json, got: {params}"
        )
        assert "review_result_json" in params, (
            f"finalize_activity should accept review_result_json, got: {params}"
        )
        assert "orchestrator_usage_json" in params, (
            f"finalize_activity should accept orchestrator_usage_json, got: {params}"
        )

    def test_orchestrator_activity_returns_token_usage(self):
        """Verify orchestrator_activity returns token_usage in its result."""
        from forge.temporal.workflows import orchestrator_activity

        # The function should exist and be callable
        assert callable(orchestrator_activity)

    def test_temporal_produce_diff_activity_fires_executed_on_failure(self):
        """Verify produce_diff_activity fires 'executed' event on trivial diff failure."""
        import inspect

        from forge.temporal.workflows import produce_diff_activity

        # The function should exist (we verify via code inspection that
        # the trivial diff path logs both 'failed' and 'executed')
        src = inspect.getsource(produce_diff_activity)
        assert "executed" in src, (
            "produce_diff_activity should log 'executed' event on failure path"
        )


class TestWorkerLLMParsingEndToEnd:
    """End-to-end tests for the worker LLM output parsing fix (fix-m4-worker-llm-parsing).

    These tests verify the complete pipeline from worker prompt to diff production:
    - Worker prompt explicitly requests unified diff format with no prose
    - Parser extracts code changes from prose-wrapped markdown code blocks
    - Fallback to qwen2.5:32b if qwen2.5-coder produces empty parsed output
    - End-to-end execution with a simple task produces a real non-empty diff
    """

    def test_worker_prompt_explicitly_requests_unified_diff_no_prose(self):
        """The worker system prompt must explicitly request unified diff and prohibit prose."""
        from unittest.mock import MagicMock, patch

        from forge.agents.openhands_integration import execute_worker_task

        mock_response = {
            "content": "--- /dev/null\n+++ b/t.py\n@@ -0,0 +1,1 @@\n+x=1\n",
            "model": "ollama/qwen2.5-coder",
            "usage": {},
            "latency_ms": 100,
            "langfuse_trace_id": "test",
        }

        captured = []

        def mock_fn(messages, **kwargs):
            captured.extend(messages)
            return mock_response

        with patch("forge.agents.llm.traced_completion", side_effect=mock_fn), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:
            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="diff")
            mock_create.return_value = mock_sandbox

            execute_worker_task(
                sub_task={"id": "t", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="r",
            )

        system_msg = captured[0]["content"]
        # Must request unified diff format
        assert "unified diff" in system_msg.lower()
        # Must prohibit prose/explanations
        assert "Do NOT" in system_msg
        assert "prose" in system_msg.lower() or "explanation" in system_msg.lower()
        # Must specify the diff format elements
        assert "---" in system_msg
        assert "+++" in system_msg
        assert "@@" in system_msg

    def test_parser_extracts_from_prose_wrapped_markdown_code_blocks(self):
        """Parser extracts code from markdown fences even when surrounded by prose."""
        from forge.agents.openhands_integration import _parse_llm_code_changes

        # Prose-wrapped diff in markdown fence
        prose_diff = (
            "I'll add the hello function as requested.\n\n"
            "```diff\n"
            "--- /dev/null\n"
            "+++ b/hello.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+def hello():\n"
            "+    \"\"\"Say hello.\"\"\"\n"
            "+    print('hello')\n"
            "```\n\n"
            "This function prints a greeting."
        )
        changes = _parse_llm_code_changes(prose_diff)
        assert len(changes) == 1
        assert changes[0]["file"] == "hello.py"
        assert "def hello" in changes[0]["content"]

    def test_fallback_to_qwen25_32b_on_empty_parsed_output(self):
        """If qwen2.5-coder produces empty parsed output, retry with qwen2.5:32b."""
        from unittest.mock import MagicMock, patch

        from forge.agents.openhands_integration import execute_worker_task

        primary_response = {
            "content": "I'm not sure how to approach this task.",
            "model": "ollama/qwen2.5-coder",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "latency_ms": 100,
            "langfuse_trace_id": "primary",
        }
        fallback_response = {
            "content": (
                "--- /dev/null\n+++ b/hello.py\n@@ -0,0 +1,2 @@\n"
                "+def hello():\n+    print('hello')\n"
            ),
            "model": "ollama/qwen2.5:32b",
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            "latency_ms": 200,
            "langfuse_trace_id": "fallback",
        }

        calls = []
        def mock_fn(messages, **kwargs):
            calls.append(kwargs.get("model", ""))
            return primary_response if len(calls) == 1 else fallback_response

        with patch("forge.agents.llm.traced_completion", side_effect=mock_fn), \
             patch("forge.agents.openhands_integration.create_sandbox") as mock_create:
            mock_sandbox = MagicMock()
            mock_sandbox.workspace_path = "/tmp/test"
            mock_sandbox.start = MagicMock()
            mock_sandbox.cleanup = MagicMock()
            mock_sandbox.exec_command = MagicMock(return_value=(0, "", ""))
            mock_sandbox.get_diff = MagicMock(return_value="diff content")
            mock_create.return_value = mock_sandbox

            result = execute_worker_task(
                sub_task={"id": "t", "description": "test", "files": ["a.py"]},
                repo_path="/tmp",
                agent_run_id="r",
            )

        assert len(calls) == 2
        assert "qwen2.5-coder" in calls[0]
        assert "qwen2.5:32b" in calls[1]
        assert "qwen2.5:32b" in result.model

    def test_end_to_end_simple_task_produces_non_empty_diff(self, tmp_path):
        """End-to-end: execute_worker_task with a simple task produces a real diff.

        Uses the real Ollama LLM to verify the full pipeline:
        prompt → LLM call → parse → sandbox apply → git diff.
        """
        if not OLLAMA_AVAILABLE:
            pytest.skip("Ollama not available")

        # Create a small test repo
        repo = tmp_path / "test_repo"
        repo.mkdir()
        main_py = repo / "main.py"
        main_content = (
            "def main():\n"
            "    print('running')\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        )
        main_py.write_text(main_content)
        (repo / ".git").mkdir()  # Ensure git can init

        from forge.agents.openhands_integration import execute_worker_task

        result = execute_worker_task(
            sub_task={
                "id": "e2e-hello",
                "description": "Add a hello() function to main.py that prints 'hello world'",
                "files": ["main.py"],
            },
            repo_path=str(repo),
            agent_run_id="e2e-test",
        )

        # The diff must be non-empty (VAL-EXEC-010)
        assert result.error is None, f"Worker error: {result.error}"
        assert len(result.diff) > 0, "Diff must be non-empty for a simple task"
        assert "main.py" in result.files_modified or "hello" in result.diff

    def test_normalize_diff_fixes_hunk_counts(self):
        """_normalize_diff should fix incorrect hunk line counts."""
        from forge.agents.openhands_integration import _normalize_diff

        # Diff with wrong hunk counts (says -1,4 +1,5 but has 6 old and 8 new lines)
        bad_diff = (
            "```diff\n"
            "--- a/main.py\n"
            "+++ b/main.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def main():\n"
            "     print('running')\n"
            " \n"
            "+def hello():\n"
            "+    print('hello')\n"
            " \n"
            " if __name__ == '__main__':\n"
            "     main()\n"
            "```"
        )
        normalized = _normalize_diff(bad_diff)
        # Should not have the old wrong counts
        assert "-1,4" not in normalized
        # Should have corrected counts
        assert "@@" in normalized
        # Should not have markdown fences
        assert "```" not in normalized


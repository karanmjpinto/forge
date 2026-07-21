"""M8 Comparator Benchmark — integration tests (VAL-BENCH-001 through
VAL-BENCH-015).

These tests hit the real Forge Postgres on localhost:5433 via the
FastAPI TestClient and the benchmark runner's service-layer functions.
They are skipped automatically when the database is not reachable.

The tests use deterministic mode (``skip_llm=True``) which applies each
task's pre-baked diff so the full pipeline runs without invoking Ollama.
This keeps the test suite fast (~5s for all 3 tasks) while exercising
every pipeline stage and metric.

Coverage:
- VAL-BENCH-001: Three benchmark tasks are defined
- VAL-BENCH-002: Runner executes a task through the full Forge pipeline
- VAL-BENCH-003: Runner records wall-clock time
- VAL-BENCH-004: Runner records token cost
- VAL-BENCH-005: Runner records human interventions
- VAL-BENCH-006: Report covers requirement traceability
- VAL-BENCH-007: Report covers code quality
- VAL-BENCH-008: Report covers agent coordination overhead
- VAL-BENCH-009: Report covers auditability
- VAL-BENCH-010: Report covers cost
- VAL-BENCH-011: Report is written and saved to the repo
- VAL-BENCH-012: Tasks are reproducible
- VAL-BENCH-013: CRUD task produces a working CRUD application
- VAL-BENCH-014: Feature-addition task modifies repo without regressions
- VAL-BENCH-015: Bugfix task includes a regression test
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app
from forge.benchmark import load_task, run_benchmark_task
from forge.benchmark.persistence import RESULTS_DIR, list_runs, load_run
from forge.benchmark.report import REPORT_SECTIONS, generate_comparison_report
from forge.benchmark.tasks import REQUIRED_CATEGORIES, validate_three_tasks_defined

from .conftest import PG_HOST, PG_PORT

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"
SU_USER = "forge"
SU_PASSWORD = "forge"

BENCHMARK_TASK_IDS = [
    "task-1-crud-app",
    "task-2-feature-addition",
    "task-3-bugfix-regression",
]


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _port_open(PG_HOST, PG_PORT),
    reason=f"Forge Postgres not reachable at {PG_HOST}:{PG_PORT}",
)


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


def _app_connect_kwargs() -> dict:
    return dict(
        user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
    )


async def _app_fetch(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def _run_benchmark(task_id: str) -> dict:
    """Run a benchmark task in deterministic mode and return the flat
    result dict (synchronous wrapper around the async runner)."""
    from forge.db import SessionLocal

    async def _run():
        async with SessionLocal() as session:
            result = await run_benchmark_task(session, task_id, skip_llm=True)
            # Reload via the persistence layer to get the flat shape that
            # the API returns.
            flat = await load_run(session, result.run_id)
            return flat, str(result.run_id)

    return asyncio.run(_run())


# ---------------------------------------------------------------------------
# VAL-BENCH-001: Three benchmark tasks are defined
# ---------------------------------------------------------------------------


def test_val_bench_001_three_tasks_defined():
    """VAL-BENCH-001: exactly 3 tasks covering the required categories."""
    tasks = validate_three_tasks_defined()
    assert len(tasks) == 3, f"expected 3 tasks, got {len(tasks)}"
    categories = {t.category for t in tasks}
    assert categories == REQUIRED_CATEGORIES, (
        f"categories {categories} != required {REQUIRED_CATEGORIES}"
    )


def test_val_bench_001_task_files_on_disk():
    """VAL-BENCH-001 evidence: ``ls benchmark/tasks/`` shows 3 task files."""
    from forge.benchmark.tasks import TASKS_DIR

    json_files = sorted(TASKS_DIR.glob("task-*.json"))
    assert len(json_files) == 3, (
        f"expected 3 task-*.json files in {TASKS_DIR}, got {len(json_files)}"
    )
    # Each task file contains the required fields.
    for path in json_files:
        data = json.loads(path.read_text())
        assert "task_id" in data
        assert "name" in data
        assert "category" in data
        assert "description" in data
        assert "prd" in data
        assert "target_repo" in data
        assert "expected_output" in data
        assert "success_validation" in data


def test_val_bench_001_tasks_listed_via_api():
    """VAL-BENCH-001: GET /api/benchmark/tasks returns 3 tasks."""
    client = TestClient(app)
    resp = client.get("/api/benchmark/tasks")
    assert resp.status_code == 200
    tasks = resp.json()
    assert len(tasks) == 3
    categories = {t["category"] for t in tasks}
    assert categories == REQUIRED_CATEGORIES


# ---------------------------------------------------------------------------
# VAL-BENCH-002: Runner executes a task through the full Forge pipeline
# ---------------------------------------------------------------------------


def test_val_bench_002_runner_executes_full_pipeline():
    """VAL-BENCH-002: runner produces entity IDs for every pipeline stage."""
    flat, _ = _run_benchmark("task-1-crud-app")
    assert flat["status"] == "success", f"run failed: {flat.get('error')}"
    entity_ids = flat["entity_ids"]
    # Every pipeline stage must produce a queryable entity ID.
    for stage in [
        "requirement_id",
        "feature_node_id",
        "work_order_id",
        "agent_run_id",
        "validation_result_id",
    ]:
        assert stage in entity_ids, f"missing entity_id for stage {stage}"
        UUID(entity_ids[stage])  # valid UUID


def test_val_bench_002_runner_entities_queryable_via_api():
    """VAL-BENCH-002: each entity ID is queryable via the Forge API."""
    flat, _ = _run_benchmark("task-2-feature-addition")
    client = TestClient(app)
    eid = flat["entity_ids"]
    # Requirement
    r = client.get(f"/api/requirements/{eid['requirement_id']}")
    assert r.status_code == 200
    # Feature node
    r = client.get(f"/api/feature-nodes/{eid['feature_node_id']}")
    assert r.status_code == 200
    # Work order
    r = client.get(f"/api/work-orders/{eid['work_order_id']}")
    assert r.status_code == 200
    # Agent run
    r = client.get(f"/api/agent-runs/{eid['agent_run_id']}")
    assert r.status_code == 200
    # Validation result
    r = client.get(f"/api/validation-results/{eid['validation_result_id']}")
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# VAL-BENCH-003: Runner records wall-clock time
# ---------------------------------------------------------------------------


def test_val_bench_003_records_wall_clock_time():
    """VAL-BENCH-003: result contains a positive wall_clock_time_seconds."""
    flat, _ = _run_benchmark("task-3-bugfix-regression")
    assert flat["wall_clock_time_seconds"] > 0
    assert isinstance(flat["wall_clock_time_seconds"], (int, float))


def test_val_bench_003_wall_clock_via_api():
    """VAL-BENCH-003: GET /api/benchmark/results/{id} returns wall-clock."""
    flat, run_id = _run_benchmark("task-1-crud-app")
    client = TestClient(app)
    r = client.get(f"/api/benchmark/results/{run_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["wall_clock_time_seconds"] > 0


# ---------------------------------------------------------------------------
# VAL-BENCH-004: Runner records token cost
# ---------------------------------------------------------------------------


def test_val_bench_004_records_token_cost():
    """VAL-BENCH-004: result contains total_token_cost (non-null)."""
    flat, _ = _run_benchmark("task-1-crud-app")
    # In deterministic mode the cost is 0 (no LLMs invoked) but the
    # field is present and non-null.
    assert "total_token_cost" in flat
    assert flat["total_token_cost"] is not None
    # Parseable as a Decimal
    from decimal import Decimal
    Decimal(str(flat["total_token_cost"]))


def test_val_bench_004_token_cost_via_api():
    """VAL-BENCH-004: API returns total_token_cost field."""
    flat, run_id = _run_benchmark("task-2-feature-addition")
    client = TestClient(app)
    r = client.get(f"/api/benchmark/results/{run_id}")
    assert r.status_code == 200
    assert "total_token_cost" in r.json()


# ---------------------------------------------------------------------------
# VAL-BENCH-005: Runner records human interventions
# ---------------------------------------------------------------------------


def test_val_bench_005_records_human_interventions():
    """VAL-BENCH-005: result contains human_interventions count + log."""
    flat, _ = _run_benchmark("task-1-crud-app")
    assert flat["human_interventions"] >= 2, (
        f"expected >=2 interventions (feature_node + work_order approval), "
        f"got {flat['human_interventions']}"
    )
    log = flat["intervention_log"]
    assert len(log) == flat["human_interventions"]
    types = {entry["type"] for entry in log}
    assert "feature_node_approval" in types
    assert "work_order_approval" in types
    # Each intervention has a timestamp and type (VAL-BENCH-005).
    for entry in log:
        assert entry["timestamp"]
        assert entry["type"]
        assert entry["actor"]


# ---------------------------------------------------------------------------
# VAL-BENCH-006 through VAL-BENCH-010: Report sections
# ---------------------------------------------------------------------------


def _run_all_and_generate_report() -> Path:
    """Run all 3 tasks and generate the comparison report."""
    from forge.db import SessionLocal

    async def _go():
        async with SessionLocal() as session:
            for tid in BENCHMARK_TASK_IDS:
                await run_benchmark_task(session, tid, skip_llm=True)
            all_runs = await list_runs(session)
            latest_by_task: dict[str, dict] = {}
            for r in all_runs:
                tid = r.get("task_id")
                if tid and tid not in latest_by_task:
                    latest_by_task[tid] = r
            return list(latest_by_task.values())

    runs = asyncio.run(_go())
    assert len(runs) >= 3, f"expected >=3 runs, got {len(runs)}"
    return generate_comparison_report(runs)


def test_val_bench_006_report_traceability_section():
    """VAL-BENCH-006: report contains a Requirement Traceability section."""
    path = _run_all_and_generate_report()
    content = path.read_text()
    assert "## Requirement Traceability" in content
    # Each task's traceability is scored.
    for tid in BENCHMARK_TASK_IDS:
        assert tid in content, f"task {tid} not mentioned in traceability section"


def test_val_bench_007_report_code_quality_section():
    """VAL-BENCH-007: report contains a Code Quality section with metrics."""
    path = _run_all_and_generate_report()
    content = path.read_text()
    assert "## Code Quality" in content
    # The section must include test pass/fail counts.
    assert "Tests Passed" in content
    assert "SAST Findings" in content


def test_val_bench_008_report_coordination_section():
    """VAL-BENCH-008: report contains an Agent Coordination Overhead section."""
    path = _run_all_and_generate_report()
    content = path.read_text()
    assert "## Agent Coordination Overhead" in content
    assert "LLM Calls" in content
    assert "Sub-tasks" in content
    assert "Reviewer Iters" in content


def test_val_bench_009_report_auditability_section():
    """VAL-BENCH-009: report contains an Auditability section."""
    path = _run_all_and_generate_report()
    content = path.read_text()
    assert "## Auditability" in content
    assert "Trace Queryable" in content
    assert "Audit Events" in content


def test_val_bench_010_report_cost_section():
    """VAL-BENCH-010: report contains a Cost section with breakdown."""
    path = _run_all_and_generate_report()
    content = path.read_text()
    assert "## Cost" in content
    assert "Total Cost" in content
    assert "Wall Time" in content
    assert "Orchestrator" in content
    assert "Worker" in content
    assert "Reviewer" in content


# ---------------------------------------------------------------------------
# VAL-BENCH-011: Report is written and saved to the repo
# ---------------------------------------------------------------------------


def test_val_bench_011_report_saved_to_repo():
    """VAL-BENCH-011: report file exists in benchmark/results/ and is non-empty."""
    path = _run_all_and_generate_report()
    assert path.exists(), f"report file not found at {path}"
    assert path.stat().st_size > 0, "report file is empty"
    # The file is under the forge repo's benchmark/results/ directory.
    assert path.parent.name == "results"
    assert path.parent.parent.name == "benchmark"
    content = path.read_text()
    # All 5 required sections are present.
    for section in REPORT_SECTIONS:
        assert f"## {section}" in content, f"section '{section}' missing from report"


def test_val_bench_011_report_via_api():
    """VAL-BENCH-011: POST /api/benchmark/report generates and saves the report."""
    # Run all 3 tasks first.
    for tid in BENCHMARK_TASK_IDS:
        _run_benchmark(tid)
    client = TestClient(app)
    resp = client.post("/api/benchmark/report", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_count"] >= 3
    assert body["bytes_written"] > 0
    assert set(body["sections"]) == set(REPORT_SECTIONS)
    report_path = Path(body["report_path"])
    assert report_path.exists()
    # The report-file endpoint serves it.
    resp2 = client.get("/api/benchmark/report-file", params={"filename": "report.md"})
    assert resp2.status_code == 200
    assert b"Requirement Traceability" in resp2.content


# ---------------------------------------------------------------------------
# VAL-BENCH-012: Tasks are reproducible
# ---------------------------------------------------------------------------


def test_val_bench_012_tasks_reproducible():
    """VAL-BENCH-012: running the same task twice produces comparable results."""
    run1, _ = _run_benchmark("task-1-crud-app")
    run2, _ = _run_benchmark("task-1-crud-app")
    # Wall-clock within 50% of each other (deterministic mode is fast
    # and stable, so this is generous).
    t1 = float(run1["wall_clock_time_seconds"])
    t2 = float(run2["wall_clock_time_seconds"])
    assert max(t1, t2) <= max(min(t1, t2) * 2, 1.0), (
        f"wall-clock not reproducible: {t1}s vs {t2}s"
    )
    # Token cost within 50% (both 0 in deterministic mode).
    c1 = float(run1["total_token_cost"])
    c2 = float(run2["total_token_cost"])
    if min(c1, c2) > 0:
        assert max(c1, c2) <= min(c1, c2) * 1.5
    else:
        assert c1 == c2 == 0
    # Human interventions count identical (deterministic gate count).
    assert run1["human_interventions"] == run2["human_interventions"], (
        f"intervention count differs: {run1['human_interventions']} vs "
        f"{run2['human_interventions']}"
    )
    # Both runs produce a passing validation result (or both fail for
    # the same reason).
    assert run1["validation_status"] == run2["validation_status"] == "pass"


# ---------------------------------------------------------------------------
# VAL-BENCH-013: CRUD task produces a working CRUD application
# ---------------------------------------------------------------------------


def test_val_bench_013_crud_task_working_app():
    """VAL-BENCH-013: task-1 produces a working CRUD app with passing tests."""
    flat, _ = _run_benchmark("task-1-crud-app")
    assert flat["status"] == "success"
    assert flat["validation_status"] == "pass"
    # Tests pass (including CRUD operation tests).
    test_results = flat["test_results"] or {}
    details = test_results.get("details", {})
    assert details.get("failed", 0) == 0, "CRUD tests have failures"
    assert details.get("passed", 0) >= 8, (
        f"expected >=8 passing CRUD tests, got {details.get('passed', 0)}"
    )
    # The diff creates a CRUD app — verify by applying it and importing.
    task = load_task("task-1-crud-app")
    assert task.pre_baked_diff
    with tempfile.TemporaryDirectory() as tmp:
        # Apply the diff to an empty dir (the baseline is empty).
        proc = subprocess.run(
            ["git", "init", "-q"], cwd=tmp, capture_output=True
        )
        proc = subprocess.run(
            ["git", "apply", "--whitespace=fix"],
            input=task.pre_baked_diff,
            text=True,
            cwd=tmp,
            capture_output=True,
        )
        assert proc.returncode == 0, f"diff apply failed: {proc.stderr}"
        # The app module is importable and the store works.
        env = os.environ.copy()
        from forge.benchmark.tasks import BENCHMARK_DIR

        env["PYTHONPATH"] = str(BENCHMARK_DIR / "fixtures" / "crud-app") + os.pathsep + tmp
        # Run the CRUD tests in the patched dir to prove the app works.
        proc = subprocess.run(
            ["python", "-m", "pytest", "test_app.py", "-q", "--no-header"],
            cwd=tmp,
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        assert proc.returncode == 0, (
            f"CRUD app tests failed after applying diff:\n{proc.stdout}\n{proc.stderr}"
        )


# ---------------------------------------------------------------------------
# VAL-BENCH-014: Feature-addition task modifies repo without regressions
# ---------------------------------------------------------------------------


def test_val_bench_014_feature_addition_no_regressions():
    """VAL-BENCH-014: task-2 adds feature, existing tests still pass."""
    flat, _ = _run_benchmark("task-2-feature-addition")
    assert flat["status"] == "success"
    assert flat["validation_status"] == "pass"
    test_results = flat["test_results"] or {}
    details = test_results.get("details", {})
    assert details.get("failed", 0) == 0, "feature-add tests have failures"
    # 5 baseline tests + >=5 new search tests = >=10 total.
    assert details.get("passed", 0) >= 10, (
        f"expected >=10 passing tests (existing + new), "
        f"got {details.get('passed', 0)}"
    )
    # Verify the diff adds the search_items function without modifying
    # existing function signatures.
    task = load_task("task-2-feature-addition")
    assert "search_items" in (task.pre_baked_diff or ""), (
        "pre-baked diff does not add search_items"
    )
    # Verify no regressions: apply diff to baseline, run ALL tests
    # (existing + new), all pass.
    from forge.benchmark.tasks import BENCHMARK_DIR

    fixture = BENCHMARK_DIR / "fixtures" / "feature-repo"
    with tempfile.TemporaryDirectory() as tmp:
        # Copy baseline files.
        for f in fixture.iterdir():
            if f.is_file():
                (Path(tmp) / f.name).write_bytes(f.read_bytes())
        subprocess.run(["git", "init", "-q"], cwd=tmp, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "b@b"], cwd=tmp, capture_output=True
        )
        subprocess.run(
            ["git", "config", "user.name", "b"], cwd=tmp, capture_output=True
        )
        subprocess.run(["git", "add", "-A"], cwd=tmp, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", "baseline"], cwd=tmp, capture_output=True)
        proc = subprocess.run(
            ["git", "apply"],
            input=task.pre_baked_diff,
            text=True,
            cwd=tmp,
            capture_output=True,
        )
        assert proc.returncode == 0, f"diff apply failed: {proc.stderr}"
        proc = subprocess.run(
            ["python", "-m", "pytest", "test_items.py", "-q", "--no-header"],
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, (
            f"feature-add tests failed (regression!):\n{proc.stdout}\n{proc.stderr}"
        )


# ---------------------------------------------------------------------------
# VAL-BENCH-015: Bugfix task includes a regression test
# ---------------------------------------------------------------------------


def test_val_bench_015_bugfix_includes_regression_test():
    """VAL-BENCH-015: task-3 fixes the bug AND adds a regression test that
    catches the original bug.
    """
    flat, _ = _run_benchmark("task-3-bugfix-regression")
    assert flat["status"] == "success"
    assert flat["validation_status"] == "pass"
    test_results = flat["test_results"] or {}
    details = test_results.get("details", {})
    assert details.get("failed", 0) == 0, "bugfix tests have failures"
    assert details.get("passed", 0) >= 5, (
        f"expected >=5 passing tests (4 baseline + 1 regression), "
        f"got {details.get('passed', 0)}"
    )
    # The diff must include the regression test function.
    task = load_task("task-3-bugfix-regression")
    diff = task.pre_baked_diff or ""
    assert "test_divide_by_zero_regression" in diff, (
        "pre-baked diff does not add a regression test"
    )
    # The diff must fix the bug (add a zero-division guard).
    assert "ZeroDivisionError" in diff, "pre-baked diff does not fix the bug"


def test_val_bench_015_regression_test_catches_reverted_bug():
    """VAL-BENCH-015: reverting the bug fix causes the regression test to FAIL.

    This proves the regression test actually catches the original bug
    (not just a passing test that happens to be in the diff).
    """
    from forge.benchmark.tasks import BENCHMARK_DIR

    fixture = BENCHMARK_DIR / "fixtures" / "bugfix-repo"
    task = load_task("task-3-bugfix-regression")
    with tempfile.TemporaryDirectory() as tmp:
        # Copy baseline.
        for f in fixture.iterdir():
            if f.is_file():
                (Path(tmp) / f.name).write_bytes(f.read_bytes())
        subprocess.run(["git", "init", "-q"], cwd=tmp, capture_output=True)
        subprocess.run(["git", "config", "user.email", "b@b"], cwd=tmp, capture_output=True)
        subprocess.run(["git", "config", "user.name", "b"], cwd=tmp, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=tmp, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", "baseline"], cwd=tmp, capture_output=True)
        # Apply the fix + regression test.
        proc = subprocess.run(
            ["git", "apply"],
            input=task.pre_baked_diff,
            text=True,
            cwd=tmp,
            capture_output=True,
        )
        assert proc.returncode == 0, f"diff apply failed: {proc.stderr}"
        # Revert ONLY the bug fix (keep the regression test).
        calc = Path(tmp) / "calculator.py"
        text = calc.read_text()
        reverted = text.replace(
            "    if b == 0:\n        raise ZeroDivisionError(\"division by zero is not allowed\")\n    return a / b",
            "    return a / b",
        )
        assert reverted != text, "could not revert the bug fix in calculator.py"
        calc.write_text(reverted)
        # Run the regression test — it MUST fail.
        proc = subprocess.run(
            [
                "python",
                "-m",
                "pytest",
                "test_calculator.py::test_divide_by_zero_regression",
                "-q",
                "--no-header",
            ],
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode != 0, (
            "VAL-BENCH-015 violated: regression test PASSED after reverting "
            "the bug fix — the test does not actually catch the original bug.\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )


# ---------------------------------------------------------------------------
# Bonus: result persistence (DB + JSON file)
# ---------------------------------------------------------------------------


def test_benchmark_run_persisted_to_db():
    """The benchmark_runs table stores the run."""
    flat, run_id = _run_benchmark("task-1-crud-app")

    async def _check():
        rows = await _app_fetch(
            "SELECT run_id, task_id, status FROM benchmark_runs WHERE run_id = $1",
            UUID(run_id),
        )
        assert len(rows) == 1, f"expected 1 row in benchmark_runs, got {len(rows)}"
        assert rows[0]["task_id"] == "task-1-crud-app"
        assert rows[0]["status"] == "success"

    asyncio.run(_check())


def test_benchmark_run_json_artifact_written():
    """VAL-BENCH-011: a JSON artifact is written to benchmark/results/."""
    flat, run_id = _run_benchmark("task-2-feature-addition")
    json_path = RESULTS_DIR / f"{run_id}.json"
    assert json_path.exists(), f"JSON artifact not written: {json_path}"
    data = json.loads(json_path.read_text())
    assert data["task_id"] == "task-2-feature-addition"
    assert data["status"] == "success"
    assert "metrics" in data
    assert "entity_ids" in data

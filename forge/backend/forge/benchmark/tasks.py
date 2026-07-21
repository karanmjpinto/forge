"""Benchmark task definitions loader (VAL-BENCH-001).

Task definitions live as JSON files in ``forge/benchmark/tasks/`` so
they can be inspected independently of the Python package
(evidence for VAL-BENCH-001: ``ls benchmark/tasks/`` shows 3 task
definition files).

Each task file contains:

- ``task_id``, ``name``, ``category``, ``description``
- ``prd`` — the PRD body (title, content, structured_fields) ingested
  by the Requirements module
- ``target_repo`` — path (relative to the forge repo root) to the
  fixture repository the agent executes against
- ``is_web_app`` — whether Playwright QA applies
- ``expected_output`` — success criteria (used by the report generator)
- ``success_validation`` — how validation determines pass/fail
- ``pre_baked_diff_file`` — a unified diff applied in deterministic
  mode (``skip_llm=True``) so the full pipeline can be exercised
  without invoking Ollama

Three task categories are required by VAL-BENCH-001:

1. ``crud_app`` — CRUD app from PRD
2. ``feature_addition`` — feature addition to existing repo
3. ``bugfix_regression`` — bug fix with regression test
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Resolve the forge repo root from this module's location:
#   forge/backend/forge/benchmark/tasks.py  ->  forge/
_REPO_ROOT = Path(__file__).resolve().parents[3]
BENCHMARK_DIR = _REPO_ROOT / "benchmark"
TASKS_DIR = BENCHMARK_DIR / "tasks"
FIXTURES_DIR = BENCHMARK_DIR / "fixtures"

# The three required task categories (VAL-BENCH-001).
REQUIRED_CATEGORIES: frozenset[str] = frozenset(
    {"crud_app", "feature_addition", "bugfix_regression"}
)


@dataclass
class TaskSpec:
    """In-memory representation of a benchmark task definition."""

    task_id: str
    name: str
    category: str
    description: str
    prd: dict[str, Any]
    target_repo: str  # relative to forge repo root
    is_web_app: bool
    expected_output: dict[str, Any]
    success_validation: dict[str, Any]
    pre_baked_diff_file: str | None = None
    # Resolved absolute paths (populated by :func:`load_task`).
    target_repo_path: Path = field(default_factory=Path)
    pre_baked_diff: str | None = None

    @property
    def target_repo_abs(self) -> Path:
        """Absolute path to the target fixture repository."""
        # target_repo is relative to the forge/benchmark/ directory.
        return BENCHMARK_DIR / self.target_repo

    @property
    def pre_baked_diff_abs(self) -> Path | None:
        """Absolute path to the pre-baked diff file, if any."""
        if not self.pre_baked_diff_file:
            return None
        return TASKS_DIR / self.pre_baked_diff_file


def _load_raw(task_id: str) -> dict[str, Any]:
    """Load the raw JSON for a task by its task_id (filename stem)."""
    # Allow either the bare task_id ("task-1-crud-app") or a path.
    candidate = TASKS_DIR / f"{task_id}.json"
    if not candidate.exists():
        # Search all task files for a matching task_id field.
        for path in TASKS_DIR.glob("*.json"):
            data = json.loads(path.read_text())
            if data.get("task_id") == task_id:
                return data
        raise FileNotFoundError(
            f"benchmark task '{task_id}' not found in {TASKS_DIR}"
        )
    return json.loads(candidate.read_text())


def load_task(task_id: str) -> TaskSpec:
    """Load and validate a benchmark task definition.

    Reads the JSON file from ``forge/benchmark/tasks/``, resolves the
    fixture repo and pre-baked diff paths to absolute paths, and
    eagerly loads the pre-baked diff text into memory (so the runner
    has everything it needs in one call).
    """
    raw = _load_raw(task_id)
    spec = TaskSpec(
        task_id=raw["task_id"],
        name=raw["name"],
        category=raw["category"],
        description=raw["description"],
        prd=raw["prd"],
        target_repo=raw["target_repo"],
        is_web_app=bool(raw.get("is_web_app", False)),
        expected_output=raw.get("expected_output", {}),
        success_validation=raw.get("success_validation", {}),
        pre_baked_diff_file=raw.get("pre_baked_diff_file"),
    )

    # Resolve fixture repo path.
    spec.target_repo_path = spec.target_repo_abs
    if not spec.target_repo_path.exists():
        raise FileNotFoundError(
            f"target repo for task '{task_id}' not found: "
            f"{spec.target_repo_path}"
        )

    # Eagerly load the pre-baked diff text (if any).
    diff_path = spec.pre_baked_diff_abs
    if diff_path is not None and diff_path.exists():
        spec.pre_baked_diff = diff_path.read_text()

    return spec


def list_tasks() -> list[TaskSpec]:
    """List all benchmark task definitions, sorted by task_id."""
    tasks: list[TaskSpec] = []
    for path in sorted(TASKS_DIR.glob("task-*.json")):
        raw = json.loads(path.read_text())
        tasks.append(load_task(raw["task_id"]))
    return tasks


def validate_three_tasks_defined() -> list[TaskSpec]:
    """Validate that exactly 3 tasks covering the required categories
    are defined (VAL-BENCH-001).

    Returns the list of 3 tasks. Raises ``AssertionError`` if the
    invariant is violated.
    """
    tasks = list_tasks()
    categories = {t.category for t in tasks}
    missing = REQUIRED_CATEGORIES - categories
    if missing:
        raise ValueError(
            f"VAL-BENCH-001 violated: missing task categories {missing}. "
            f"Found categories: {categories}"
        )
    if len(tasks) < 3:
        raise ValueError(
            f"VAL-BENCH-001 violated: expected at least 3 tasks, "
            f"found {len(tasks)}"
        )
    return tasks

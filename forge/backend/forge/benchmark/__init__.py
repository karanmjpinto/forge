"""Forge Comparator Benchmark (M8 — VAL-BENCH-001 through VAL-BENCH-015).

This package implements the comparator benchmark for the Forge platform.

Three fixed benchmark tasks are defined in ``forge/benchmark/tasks/*.json``:

1. **task-1-crud-app** — CRUD app from a one-paragraph PRD
   (VAL-BENCH-013).
2. **task-2-feature-addition** — feature addition to an existing repo
   (VAL-BENCH-014).
3. **task-3-bugfix-regression** — bug fix with a regression test
   (VAL-BENCH-015).

The :mod:`runner` module executes a task end-to-end through the full
Forge pipeline (Requirement → FeatureNode → WorkOrder → AgentRun →
ValidationResult) and records metrics: wall-clock time, token cost, and
human interventions (VAL-BENCH-002/003/004/005).

The :mod:`report` module generates a comparison report covering the
five required dimensions — requirement traceability, code quality, agent
coordination overhead, auditability, and cost (VAL-BENCH-006 through
VAL-BENCH-010) — and writes it to ``forge/benchmark/results/``
(VAL-BENCH-011).

Tasks are reproducible (VAL-BENCH-012): running the same task twice
produces results in the same order of magnitude.

Deterministic mode (``skip_llm=True``, the default for the test suite)
applies a pre-baked diff for each task so the full pipeline can be
exercised without invoking Ollama. Live mode (``skip_llm=False``)
invokes the real LangGraph execution graph via the existing
``execute_work_order`` service function.
"""

from __future__ import annotations

from .metrics import BenchmarkMetrics, HumanIntervention
from .runner import BenchmarkRunResult, run_benchmark_task
from .tasks import TaskSpec, list_tasks, load_task

__all__ = [
    "BenchmarkMetrics",
    "BenchmarkRunResult",
    "HumanIntervention",
    "TaskSpec",
    "list_tasks",
    "load_task",
    "run_benchmark_task",
]

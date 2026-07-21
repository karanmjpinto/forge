# Benchmark Fixture Repos

These three fixture repositories are the target repos for the Forge
comparator benchmark (M8). Each is intentionally small so the benchmark
pipeline (extraction → work order → execution → validation) can run
end-to-end quickly and reproducibly.

| Fixture | Task | Baseline state | Pre-baked diff transforms it into |
|---|---|---|---|
| `crud-app/` | Task 1 — CRUD app from PRD | Empty directory | A working FastAPI CRUD app with in-memory store + tests |
| `feature-repo/` | Task 2 — Feature addition | `items.py` + `test_items.py` (add/get functions) | Adds `search_items()` + test (no regressions) |
| `bugfix-repo/` | Task 3 — Bugfix with regression test | `calculator.py` (buggy `divide`) + `test_calculator.py` | Fixes `divide` + adds `test_divide_by_zero_regression` |

## Usage

The benchmark runner (`forge/backend/forge/benchmark/runner.py`) reads
task definitions from `forge/benchmark/tasks/*.json`, which reference
these fixtures by relative path. In deterministic mode (`skip_llm=True`,
the default for tests), the runner applies the pre-baked diff embedded
in the task definition so the full pipeline can be exercised without
invoking Ollama. In live mode (`skip_llm=False`), the runner invokes the
real LangGraph execution graph (orchestrator → workers → reviewer) via
the existing `/api/work-orders/{id}/execute` endpoint.

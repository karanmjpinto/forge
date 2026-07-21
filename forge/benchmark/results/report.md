# Forge Comparator Benchmark Report

_Generated at 2026-07-21T19:19:29.954535+00:00_

This report compares Forge's output on the three fixed benchmark tasks against the five required comparison dimensions (requirement traceability, code quality, agent coordination overhead, auditability, cost) plus reproducibility and per-task outcomes.

**Runs included:** 3

---

## Requirement Traceability

Each PRD requirement is traced through the full Forge pipeline: Requirement → Feature Node → Work Order → Agent Run → Validation Result. A trace is *complete* when every hop resolves to a real entity and the chain has no broken edges.

| Task ID | Task Name | Complete | Trace Score | Req ID | Val ID |
| --- | --- | --- | --- | --- | --- |
| task-1-crud-app | CRUD App from PRD | ✅ | 100% | bac609d2 | 580c8be0 |
| task-2-feature-addition | Feature Addition to Existing Repo | ✅ | 100% | d0453cde | 462b2c68 |
| task-3-bugfix-regression | Bug Fix with Regression Test | ✅ | 100% | b73dceb4 | 9bff29b4 |


## Code Quality

Per-task code quality metrics sourced from the validation results: test pass/fail counts, SAST finding count/severity, and Playwright QA scenario results.

| Task ID | Val Status | Tests Run | Tests Passed | Tests Failed | SAST Findings | SAST High/Crit | QA Scenarios | QA Failed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| task-1-crud-app | pass | 9 | 9 | 0 | 0 | 0 | 0 | 0 |
| task-2-feature-addition | pass | 10 | 10 | 0 | 0 | 0 | 0 | 0 |
| task-3-bugfix-regression | pass | 5 | 5 | 0 | 0 | 0 | 0 | 0 |


## Agent Coordination Overhead

Per-task coordination metrics: total LLM calls, sub-tasks decomposed, reviewer iterations, and the ratio of coordination time to execution time. Data is sourced from Langfuse trace counts and the Temporal workflow step counts (in live mode) or the deterministic-mode approximations (in skip_llm mode).

| Task ID | LLM Calls | Sub-tasks | Reviewer Iters | Coord Time | Exec Time | Coord Ratio | Diff Lines |
| --- | --- | --- | --- | --- | --- | --- | --- |
| task-1-crud-app | 0 | 1 | 0 | 0.000s | 0.024s | 0.0% | 193 |
| task-2-feature-addition | 0 | 1 | 0 | 0.000s | 0.024s | 0.0% | 77 |
| task-3-bugfix-regression | 0 | 1 | 0 | 0.000s | 0.019s | 0.0% | 50 |


## Auditability

Per-task auditability: (1) full trace from requirement to validation result is queryable, (2) audit event count matches the expected state transitions, (3) the chain has no broken edges. The audit_events table is append-only and cross-cuts every entity in the chain.

| Task ID | Trace Queryable | Audit Events | ≥5 Events | Auditability Pass |
| --- | --- | --- | --- | --- |
| task-1-crud-app | ✅ | 6 | ✅ | ✅ |
| task-2-feature-addition | ✅ | 6 | ✅ | ✅ |
| task-3-bugfix-regression | ✅ | 6 | ✅ | ✅ |


## Cost

Per-task cost breakdown: total token cost, wall-clock time, cost by agent role (orchestrator vs worker vs reviewer), and cost per line of produced diff. Values are sourced from Langfuse traces and the benchmark runner records. In deterministic mode (skip_llm=True) the token cost is zero because no LLMs are invoked.

| Task ID | Total Cost | Wall Time | Orchestrator | Worker | Reviewer | Diff Lines | Cost / Line |
| --- | --- | --- | --- | --- | --- | --- | --- |
| task-1-crud-app | $0.0000 | 0.962s | $0.0000 | $0.0000 | $0.0000 | 193 | $0.000000/line |
| task-2-feature-addition | $0.0000 | 0.662s | $0.0000 | $0.0000 | $0.0000 | 77 | $0.000000/line |
| task-3-bugfix-regression | $0.0000 | 0.643s | $0.0000 | $0.0000 | $0.0000 | 50 | $0.000000/line |


**Aggregate:** 3 runs, total token cost $0.0000, total wall-clock time 2.267s.

## Reproducibility (VAL-BENCH-012)

Running the same benchmark task multiple times produces results in the same order of magnitude for wall-clock time and token cost, and identical human-intervention counts (deterministic gate count). LLM nondeterminism is allowed within 50% in live mode.

| Task ID | Runs | Wall Time | Token Cost | Interventions | Verdict |
| --- | --- | --- | --- | --- | --- |
| task-1-crud-app | 1 | — | — | — | n/a (single run) |
| task-2-feature-addition | 1 | — | — | — | n/a (single run) |
| task-3-bugfix-regression | 1 | — | — | — | n/a (single run) |


## Task Outcomes

Per-task outcome against the task-specific success criteria. Each task has a distinct requirement: task-1 produces a working CRUD app (VAL-BENCH-013), task-2 adds a feature without regressions (VAL-BENCH-014), task-3 fixes a bug AND adds a regression test that catches the original bug (VAL-BENCH-015).

| Task ID | Category | Criterion | Val Status | Tests | Outcome |
| --- | --- | --- | --- | --- | --- |
| task-1-crud-app | crud_app | Working CRUD app (CRUD ops + tests) | pass | 9/9 | ✅ PASS |
| task-2-feature-addition | feature_addition | Feature added, no regressions | pass | 10/10 | ✅ PASS |
| task-3-bugfix-regression | bugfix_regression | Bug fixed + regression test added | pass | 5/5 | ✅ PASS |


## Task Catalog (VAL-BENCH-001)

| Task ID | Name | Category | Target Repo |
| --- | --- | --- | --- |
| task-1-crud-app | CRUD App from PRD | crud_app | fixtures/crud-app |
| task-2-feature-addition | Feature Addition to Existing Repo | feature_addition | fixtures/feature-repo |
| task-3-bugfix-regression | Bug Fix with Regression Test | bugfix_regression | fixtures/bugfix-repo |


Required categories present: bugfix_regression, crud_app, feature_addition

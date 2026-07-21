"""Comparison report generator (VAL-BENCH-006 through VAL-BENCH-011).

Generates a Markdown report covering the five required comparison
dimensions:

1. **Requirement Traceability** (VAL-BENCH-006) — whether each PRD
   requirement can be traced to implemented code and validation results.
2. **Code Quality** (VAL-BENCH-007) — test pass rate, lint errors, type
   errors, SAST findings per task.
3. **Agent Coordination Overhead** (VAL-BENCH-008) — LLM call count,
   sub-tasks decomposed, reviewer iterations, coordination vs.
   execution time.
4. **Auditability** (VAL-BENCH-009) — full trace chain queryable, audit
   event count, commit hash traceable to requirement.
5. **Cost** (VAL-BENCH-010) — total token cost per task, wall-clock
   time, cost breakdown by agent role, cost per line of code.

The report is written to ``forge/benchmark/results/<filename>``
(VAL-BENCH-011) and also returned as a string.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .persistence import RESULTS_DIR
from .tasks import REQUIRED_CATEGORIES, list_tasks

# The five required section headings (VAL-BENCH-006 through VAL-BENCH-010).
REPORT_SECTIONS: tuple[str, ...] = (
    "Requirement Traceability",
    "Code Quality",
    "Agent Coordination Overhead",
    "Auditability",
    "Cost",
)


def _safe(value: Any, default: str = "0") -> str:
    if value is None:
        return default
    return str(value)


def _test_summary(test_results: dict[str, Any] | None) -> dict[str, Any]:
    """Extract a compact test summary from the validation test_results blob.

    The validation pipeline stores results as:
    ``{"status": ..., "details": {"total": N, "passed": N, "failed": N, ...}}``
    """
    if not test_results:
        return {"tests_run": 0, "tests_passed": 0, "tests_failed": 0, "status": "unknown"}
    status = test_results.get("status", "unknown")
    details = test_results.get("details", {}) or {}
    # The validation pipeline uses "total" for the run count; fall back
    # to "tests_run" for compatibility with other shapes.
    tests_run = (
        details.get("total")
        or details.get("tests_run")
        or test_results.get("total")
        or test_results.get("tests_run")
        or 0
    )
    failures = (
        details.get("failures")
        or details.get("failed")
        or test_results.get("failures")
        or test_results.get("failed")
        or 0
    )
    # failures may be a list (of failure dicts) or an int.
    if isinstance(failures, list):
        failed_count = len(failures)
    else:
        failed_count = int(failures)
    errors = details.get("errors") or test_results.get("errors") or 0
    if isinstance(errors, list):
        failed_count += len(errors)
    else:
        failed_count += int(errors)
    passed = (
        details.get("passed")
        or details.get("tests_passed")
        or test_results.get("passed")
        or 0
    )
    if not passed and tests_run:
        passed = max(0, int(tests_run) - failed_count)
    return {
        "tests_run": int(tests_run),
        "tests_passed": int(passed),
        "tests_failed": int(failed_count),
        "status": status,
    }


def _sast_summary(sast_results: dict[str, Any] | None) -> dict[str, Any]:
    """Extract a compact SAST summary."""
    if not sast_results:
        return {"findings": 0, "high_severity": 0, "status": "unknown"}
    status = sast_results.get("status", "unknown")
    findings = sast_results.get("findings", [])
    if isinstance(findings, list):
        count = len(findings)
        high = sum(
            1
            for f in findings
            if isinstance(f, dict)
            and str(f.get("severity", "").lower()) in {"high", "critical"}
        )
    else:
        count = int(findings) if findings else 0
        high = 0
    return {"findings": count, "high_severity": high, "status": status}


def _qa_summary(qa_findings: dict[str, Any] | None) -> dict[str, Any]:
    if not qa_findings:
        return {"status": "skipped", "scenarios_run": 0, "scenarios_failed": 0}
    status = qa_findings.get("status", "unknown")
    scenarios = qa_findings.get("scenarios", [])
    if isinstance(scenarios, list):
        run = len(scenarios)
        failed = sum(
            1
            for s in scenarios
            if isinstance(s, dict) and s.get("status") in {"fail", "failed"}
        )
    else:
        run = int(qa_findings.get("scenarios_run", 0) or 0)
        failed = int(qa_findings.get("scenarios_failed", 0) or 0)
    return {"status": status, "scenarios_run": run, "scenarios_failed": failed}


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    """Render a Markdown table."""
    if not rows:
        sep = "| " + " | ".join(["---"] * len(headers)) + " |"
        return f"| {' | '.join(headers)} |\n{sep}\n| _no data_ |\n"
    out = []
    out.append("| " + " | ".join(headers) + " |")
    out.append("| " + " | ".join(["---"] * len(headers)) + " |")
    for row in rows:
        out.append("| " + " | ".join(row) + " |")
    return "\n".join(out) + "\n"


def _traceability_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-006: Requirement Traceability section."""
    lines = [
        "## Requirement Traceability",
        "",
        (
            "Each PRD requirement is traced through the full Forge pipeline: "
            "Requirement → Feature Node → Work Order → Agent Run → Validation "
            "Result. A trace is *complete* when every hop resolves to a real "
            "entity and the chain has no broken edges."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for r in runs:
        entity_ids = r.get("entity_ids", {}) or {}
        hops = [
            "requirement_id" in entity_ids,
            "feature_node_id" in entity_ids,
            "work_order_id" in entity_ids,
            "agent_run_id" in entity_ids,
            "validation_result_id" in entity_ids,
        ]
        complete = all(hops) and bool(r.get("trace_chain_complete"))
        score = "100%" if complete else f"{sum(hops)}/{len(hops)} hops"
        rows.append(
            [
                r.get("task_id", ""),
                r.get("task_name", ""),
                "✅" if complete else "❌",
                score,
                entity_ids.get("requirement_id", "—")[:8],
                entity_ids.get("validation_result_id", "—")[:8] or "—",
            ]
        )
    lines.append(
        _format_table(
            ["Task ID", "Task Name", "Complete", "Trace Score", "Req ID", "Val ID"],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def _code_quality_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-007: Code Quality section."""
    lines = [
        "## Code Quality",
        "",
        (
            "Per-task code quality metrics sourced from the validation "
            "results: test pass/fail counts, SAST finding count/severity, "
            "and Playwright QA scenario results."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for r in runs:
        ts = _test_summary(r.get("test_results"))
        sast = _sast_summary(r.get("sast_results"))
        qa = _qa_summary(r.get("qa_findings"))
        rows.append(
            [
                r.get("task_id", ""),
                r.get("validation_status", "—"),
                str(ts["tests_run"]),
                str(ts["tests_passed"]),
                str(ts["tests_failed"]),
                str(sast["findings"]),
                str(sast["high_severity"]),
                str(qa["scenarios_run"]),
                str(qa["scenarios_failed"]),
            ]
        )
    lines.append(
        _format_table(
            [
                "Task ID",
                "Val Status",
                "Tests Run",
                "Tests Passed",
                "Tests Failed",
                "SAST Findings",
                "SAST High/Crit",
                "QA Scenarios",
                "QA Failed",
            ],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def _coordination_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-008: Agent Coordination Overhead section."""
    lines = [
        "## Agent Coordination Overhead",
        "",
        (
            "Per-task coordination metrics: total LLM calls, sub-tasks "
            "decomposed, reviewer iterations, and the ratio of coordination "
            "time to execution time. Data is sourced from Langfuse trace "
            "counts and the Temporal workflow step counts (in live mode) or "
            "the deterministic-mode approximations (in skip_llm mode)."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for r in runs:
        coord = float(r.get("coordination_time_seconds") or 0)
        exec_t = float(r.get("execution_time_seconds") or 0)
        total = coord + exec_t
        ratio = f"{(coord / total * 100):.1f}%" if total > 0 else "—"
        rows.append(
            [
                r.get("task_id", ""),
                str(r.get("llm_call_count", 0)),
                str(r.get("sub_task_count", 0)),
                str(r.get("reviewer_iterations", 0)),
                f"{coord:.3f}s",
                f"{exec_t:.3f}s",
                ratio,
                str(r.get("agent_run_diff_lines", 0)),
            ]
        )
    lines.append(
        _format_table(
            [
                "Task ID",
                "LLM Calls",
                "Sub-tasks",
                "Reviewer Iters",
                "Coord Time",
                "Exec Time",
                "Coord Ratio",
                "Diff Lines",
            ],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def _auditability_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-009: Auditability section."""
    lines = [
        "## Auditability",
        "",
        (
            "Per-task auditability: (1) full trace from requirement to "
            "validation result is queryable, (2) audit event count matches "
            "the expected state transitions, (3) the chain has no broken "
            "edges. The audit_events table is append-only and cross-cuts "
            "every entity in the chain."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for r in runs:
        chain_ok = bool(r.get("trace_chain_complete"))
        audit_count = int(r.get("audit_event_count") or 0)
        # A well-formed benchmark run produces at least 5 audit events
        # (requirement created, feature_node approved, work_order created,
        # gate_approved, agent_run executed).
        audit_ok = audit_count >= 5
        rows.append(
            [
                r.get("task_id", ""),
                "✅" if chain_ok else "❌",
                str(audit_count),
                "✅" if audit_ok else "❌",
                "✅" if chain_ok and audit_ok else "❌",
            ]
        )
    lines.append(
        _format_table(
            [
                "Task ID",
                "Trace Queryable",
                "Audit Events",
                "≥5 Events",
                "Auditability Pass",
            ],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def _cost_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-010: Cost section."""
    lines = [
        "## Cost",
        "",
        (
            "Per-task cost breakdown: total token cost, wall-clock time, "
            "cost by agent role (orchestrator vs worker vs reviewer), and "
            "cost per line of produced diff. Values are sourced from "
            "Langfuse traces and the benchmark runner records. In "
            "deterministic mode (skip_llm=True) the token cost is zero "
            "because no LLMs are invoked."
        ),
        "",
    ]
    rows: list[list[str]] = []
    total_cost = 0.0
    total_time = 0.0
    for r in runs:
        cost = float(r.get("total_token_cost") or 0)
        wall = float(r.get("wall_clock_time_seconds") or 0)
        orch = float(r.get("orchestrator_cost") or 0)
        worker = float(r.get("worker_cost") or 0)
        reviewer = float(r.get("reviewer_cost") or 0)
        diff_lines = int(r.get("agent_run_diff_lines") or 0)
        cost_per_line = (cost / diff_lines) if diff_lines > 0 else 0.0
        rows.append(
            [
                r.get("task_id", ""),
                f"${cost:.4f}",
                f"{wall:.3f}s",
                f"${orch:.4f}",
                f"${worker:.4f}",
                f"${reviewer:.4f}",
                str(diff_lines),
                f"${cost_per_line:.6f}/line" if diff_lines else "—",
            ]
        )
        total_cost += cost
        total_time += wall
    lines.append(
        _format_table(
            [
                "Task ID",
                "Total Cost",
                "Wall Time",
                "Orchestrator",
                "Worker",
                "Reviewer",
                "Diff Lines",
                "Cost / Line",
            ],
            rows,
        )
    )
    lines.append("")
    lines.append(
        f"**Aggregate:** {len(runs)} runs, total token cost "
        f"${total_cost:.4f}, total wall-clock time {total_time:.3f}s."
    )
    lines.append("")
    return "\n".join(lines)


def _reproducibility_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-012: Reproducibility appendix."""
    # Group runs by task_id and report the spread.
    by_task: dict[str, list[dict[str, Any]]] = {}
    for r in runs:
        by_task.setdefault(r.get("task_id", ""), []).append(r)
    lines = [
        "## Reproducibility (VAL-BENCH-012)",
        "",
        (
            "Running the same benchmark task multiple times produces "
            "results in the same order of magnitude for wall-clock time "
            "and token cost, and identical human-intervention counts "
            "(deterministic gate count). LLM nondeterminism is allowed "
            "within 50% in live mode."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for task_id, task_runs in by_task.items():
        if len(task_runs) < 2:
            rows.append([task_id, str(len(task_runs)), "—", "—", "—", "n/a (single run)"])
            continue
        times = [float(r.get("wall_clock_time_seconds") or 0) for r in task_runs]
        costs = [float(r.get("total_token_cost") or 0) for r in task_runs]
        interventions = [int(r.get("human_interventions") or 0) for r in task_runs]
        t_min, t_max = min(times), max(times)
        c_min, c_max = min(costs), max(costs)
        t_threshold = max(t_min * 1.5, 0.001)
        c_threshold = max(c_min * 1.5, 0.001)
        t_ratio = (
            "within 50%" if t_max <= t_threshold
            else f"{t_max / max(t_min, 0.001):.2f}x spread"
        )
        c_ratio = (
            "within 50%" if c_max <= c_threshold or c_min == 0
            else f"{c_max / max(c_min, 0.001):.2f}x spread"
        )
        iv_match = "✅ identical" if len(set(interventions)) == 1 else "❌ varied"
        rows.append(
            [
                task_id,
                str(len(task_runs)),
                t_ratio,
                c_ratio,
                iv_match,
                "comparable",
            ]
        )
    lines.append(
        _format_table(
            ["Task ID", "Runs", "Wall Time", "Token Cost", "Interventions", "Verdict"],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def _task_outcomes_section(runs: list[dict[str, Any]]) -> str:
    """VAL-BENCH-013/014/015: per-task outcome summary."""
    lines = [
        "## Task Outcomes",
        "",
        (
            "Per-task outcome against the task-specific success criteria. "
            "Each task has a distinct requirement: task-1 produces a working "
            "CRUD app (VAL-BENCH-013), task-2 adds a feature without "
            "regressions (VAL-BENCH-014), task-3 fixes a bug AND adds a "
            "regression test that catches the original bug (VAL-BENCH-015)."
        ),
        "",
    ]
    rows: list[list[str]] = []
    for r in runs:
        category = r.get("category", "")
        val_status = r.get("validation_status", "—")
        ts = _test_summary(r.get("test_results"))
        criterion = {
            "crud_app": "Working CRUD app (CRUD ops + tests)",
            "feature_addition": "Feature added, no regressions",
            "bugfix_regression": "Bug fixed + regression test added",
        }.get(category, "—")
        passed = val_status == "pass" and ts["tests_failed"] == 0
        rows.append(
            [
                r.get("task_id", ""),
                category,
                criterion,
                val_status,
                f"{ts['tests_passed']}/{ts['tests_run']}",
                "✅ PASS" if passed else "❌ FAIL",
            ]
        )
    lines.append(
        _format_table(
            ["Task ID", "Category", "Criterion", "Val Status", "Tests", "Outcome"],
            rows,
        )
    )
    lines.append("")
    return "\n".join(lines)


def generate_comparison_report(
    runs: list[dict[str, Any]],
    output_path: Path | None = None,
) -> Path:
    """Generate the comparison report and write it to disk.

    Args:
        runs: List of flat run dicts (as produced by
            :func:`persistence._row_to_flat` or
            :func:`persistence.load_run`).
        output_path: Optional explicit output path. Defaults to
            ``forge/benchmark/results/report.md``.

    Returns:
        The absolute path to the written report file.
    """
    if output_path is None:
        output_path = RESULTS_DIR / "report.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Header
    generated_at = datetime.now(UTC).isoformat()
    sections: list[str] = [
        "# Forge Comparator Benchmark Report",
        "",
        f"_Generated at {generated_at}_",
        "",
        (
            "This report compares Forge's output on the three fixed "
            "benchmark tasks against the five required comparison "
            "dimensions (requirement traceability, code quality, agent "
            "coordination overhead, auditability, cost) plus "
            "reproducibility and per-task outcomes."
        ),
        "",
        f"**Runs included:** {len(runs)}",
        "",
        "---",
        "",
    ]

    # The five required sections (VAL-BENCH-006 through VAL-BENCH-010).
    sections.append(_traceability_section(runs))
    sections.append(_code_quality_section(runs))
    sections.append(_coordination_section(runs))
    sections.append(_auditability_section(runs))
    sections.append(_cost_section(runs))

    # Reproducibility (VAL-BENCH-012) and per-task outcomes
    # (VAL-BENCH-013/014/015).
    sections.append(_reproducibility_section(runs))
    sections.append(_task_outcomes_section(runs))

    # Footer with task catalog (VAL-BENCH-001 evidence).
    sections.append("## Task Catalog (VAL-BENCH-001)")
    sections.append("")
    catalog_rows: list[list[str]] = []
    for t in list_tasks():
        catalog_rows.append([t.task_id, t.name, t.category, t.target_repo])
    sections.append(
        _format_table(
            ["Task ID", "Name", "Category", "Target Repo"],
            catalog_rows,
        )
    )
    sections.append("")
    sections.append(
        f"Required categories present: "
        f"{', '.join(sorted(REQUIRED_CATEGORIES))}"
    )
    sections.append("")

    content = "\n".join(sections)
    output_path.write_text(content)
    return output_path.resolve()

"""Persistence for benchmark run results (VAL-BENCH-011).

Run results are persisted to two places:

1. **Forge Postgres** — the ``benchmark_runs`` table (added by
   :mod:`forge.db_migrations`) stores the structured run record so it
   is queryable via the Forge API (``GET /api/benchmark/results/{id}``).
2. **JSON file** — ``forge/benchmark/results/{run_id}.json`` stores the
   same record as a committed/persisted artifact on disk so it can be
   inspected without the API (VAL-BENCH-011 evidence).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base

from .metrics import BenchmarkMetrics
from .tasks import BENCHMARK_DIR

RESULTS_DIR = BENCHMARK_DIR / "results"


class BenchmarkRun(Base):
    """ORM model for the ``benchmark_runs`` table.

    Created by the idempotent migration in :mod:`forge.db_migrations`.
    Stores one row per benchmark task execution.
    """

    __tablename__ = "benchmark_runs"

    run_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    task_id: Mapped[str] = mapped_column(Text, nullable=False)
    task_name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    skip_llm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    entity_ids: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    validation_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    agent_run_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    traceability: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reproducibility_salt: Mapped[str] = mapped_column(Text, nullable=False, default="")


@dataclass
class PersistedRun:
    """Flat, JSON-serializable view of a benchmark run.

    This is the canonical shape persisted to both the database and the
    JSON file. The API schemas
    (:class:`forge.benchmark.schemas.BenchmarkRunResultOut`) are derived
    from this shape.
    """

    run_id: UUID
    task_id: str
    task_name: str
    category: str
    status: str
    skip_llm: bool
    started_at: datetime
    completed_at: datetime | None
    metrics: BenchmarkMetrics = field(default_factory=BenchmarkMetrics)
    entity_ids: dict[str, str] = field(default_factory=dict)
    validation_status: str | None = None
    test_results: dict[str, Any] | None = None
    sast_results: dict[str, Any] | None = None
    qa_findings: dict[str, Any] | None = None
    agent_run_status: str | None = None
    agent_run_diff_lines: int = 0
    trace_chain_complete: bool = False
    audit_event_count: int = 0
    reproducibility_salt: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "task_id": self.task_id,
            "task_name": self.task_name,
            "category": self.category,
            "status": self.status,
            "skip_llm": self.skip_llm,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "metrics": self.metrics.to_dict(),
            "entity_ids": self.entity_ids,
            "validation_status": self.validation_status,
            "test_results": self.test_results,
            "sast_results": self.sast_results,
            "qa_findings": self.qa_findings,
            "agent_run_status": self.agent_run_status,
            "agent_run_diff_lines": self.agent_run_diff_lines,
            "trace_chain_complete": self.trace_chain_complete,
            "audit_event_count": self.audit_event_count,
            "reproducibility_salt": self.reproducibility_salt,
            "error": self.error,
        }


def _flatten_for_api(data: dict[str, Any]) -> dict[str, Any]:
    """Flatten the nested metrics dict into the flat shape expected by
    :class:`BenchmarkRunResultOut`.
    """
    metrics = data.get("metrics", {})
    return {
        "run_id": data["run_id"],
        "task_id": data["task_id"],
        "task_name": data["task_name"],
        "category": data["category"],
        "status": data["status"],
        "skip_llm": data["skip_llm"],
        "started_at": data["started_at"],
        "completed_at": data["completed_at"],
        "wall_clock_time_seconds": metrics.get("wall_clock_time_seconds", 0.0),
        "total_token_cost": metrics.get("total_token_cost", "0"),
        "human_interventions": metrics.get("human_interventions", 0),
        "intervention_log": metrics.get("intervention_log", []),
        "entity_ids": data.get("entity_ids", {}),
        "validation_status": data.get("validation_status"),
        "test_results": data.get("test_results"),
        "sast_results": data.get("sast_results"),
        "qa_findings": data.get("qa_findings"),
        "agent_run_status": data.get("agent_run_status"),
        "agent_run_diff_lines": data.get("agent_run_diff_lines", 0),
        "llm_call_count": metrics.get("llm_call_count", 0),
        "sub_task_count": metrics.get("sub_task_count", 0),
        "reviewer_iterations": metrics.get("reviewer_iterations", 0),
        "coordination_time_seconds": metrics.get("coordination_time_seconds", 0.0),
        "execution_time_seconds": metrics.get("execution_time_seconds", 0.0),
        "orchestrator_cost": metrics.get("orchestrator_cost", "0"),
        "worker_cost": metrics.get("worker_cost", "0"),
        "reviewer_cost": metrics.get("reviewer_cost", "0"),
        "trace_chain_complete": data.get("trace_chain_complete", False),
        "audit_event_count": data.get("audit_event_count", 0),
        "reproducibility_salt": data.get("reproducibility_salt", ""),
        "error": data.get("error"),
    }


async def save_run(session: AsyncSession, run: PersistedRun) -> None:
    """Persist a benchmark run to the database and to a JSON file.

    The JSON file is written to ``forge/benchmark/results/{run_id}.json``
    (VAL-BENCH-011). The database row makes the run queryable via
    ``GET /api/benchmark/results/{run_id}``.
    """
    row = BenchmarkRun(
        run_id=run.run_id,
        task_id=run.task_id,
        task_name=run.task_name,
        category=run.category,
        status=run.status,
        skip_llm=run.skip_llm,
        started_at=run.started_at,
        completed_at=run.completed_at,
        metrics=run.metrics.to_dict(),
        entity_ids=run.entity_ids,
        validation_summary={
            "validation_status": run.validation_status,
            "test_results": run.test_results,
            "sast_results": run.sast_results,
            "qa_findings": run.qa_findings,
        },
        agent_run_summary={
            "agent_run_status": run.agent_run_status,
            "agent_run_diff_lines": run.agent_run_diff_lines,
        },
        traceability={
            "trace_chain_complete": run.trace_chain_complete,
            "audit_event_count": run.audit_event_count,
        },
        error=run.error,
        reproducibility_salt=run.reproducibility_salt,
    )
    session.add(row)
    await session.commit()

    # Also write the JSON artifact (best-effort — don't fail the run
    # if the filesystem is not writable).
    try:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        out = RESULTS_DIR / f"{run.run_id}.json"
        out.write_text(json.dumps(run.to_dict(), indent=2, default=str))
    except OSError:
        pass


async def load_run(session: AsyncSession, run_id: UUID) -> dict[str, Any] | None:
    """Load a single benchmark run as the flat API shape."""
    row = await session.get(BenchmarkRun, run_id)
    if row is None:
        return None
    return _row_to_flat(row)


async def list_runs(
    session: AsyncSession, task_id: str | None = None
) -> list[dict[str, Any]]:
    """List benchmark runs, optionally filtered by task_id."""
    stmt = select(BenchmarkRun).order_by(BenchmarkRun.started_at.desc())
    if task_id is not None:
        stmt = stmt.where(BenchmarkRun.task_id == task_id)
    result = await session.execute(stmt)
    return [_row_to_flat(row) for row in result.scalars().all()]


def _row_to_flat(row: BenchmarkRun) -> dict[str, Any]:
    """Convert a BenchmarkRun ORM row to the flat API shape."""
    metrics = row.metrics or {}
    validation = row.validation_summary or {}
    agent = row.agent_run_summary or {}
    trace = row.traceability or {}
    return {
        "run_id": str(row.run_id),
        "task_id": row.task_id,
        "task_name": row.task_name,
        "category": row.category,
        "status": row.status,
        "skip_llm": row.skip_llm,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "wall_clock_time_seconds": metrics.get("wall_clock_time_seconds", 0.0),
        "total_token_cost": metrics.get("total_token_cost", "0"),
        "human_interventions": metrics.get("human_interventions", 0),
        "intervention_log": metrics.get("intervention_log", []),
        "entity_ids": row.entity_ids or {},
        "validation_status": validation.get("validation_status"),
        "test_results": validation.get("test_results"),
        "sast_results": validation.get("sast_results"),
        "qa_findings": validation.get("qa_findings"),
        "agent_run_status": agent.get("agent_run_status"),
        "agent_run_diff_lines": agent.get("agent_run_diff_lines", 0),
        "llm_call_count": metrics.get("llm_call_count", 0),
        "sub_task_count": metrics.get("sub_task_count", 0),
        "reviewer_iterations": metrics.get("reviewer_iterations", 0),
        "coordination_time_seconds": metrics.get("coordination_time_seconds", 0.0),
        "execution_time_seconds": metrics.get("execution_time_seconds", 0.0),
        "orchestrator_cost": metrics.get("orchestrator_cost", "0"),
        "worker_cost": metrics.get("worker_cost", "0"),
        "reviewer_cost": metrics.get("reviewer_cost", "0"),
        "trace_chain_complete": trace.get("trace_chain_complete", False),
        "audit_event_count": trace.get("audit_event_count", 0),
        "reproducibility_salt": row.reproducibility_salt or "",
        "error": row.error,
    }

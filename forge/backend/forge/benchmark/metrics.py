"""Benchmark metrics collection (VAL-BENCH-003/004/005).

The :class:`BenchmarkMetrics` dataclass captures the three required
metric dimensions:

- **Wall-clock time** (VAL-BENCH-003): total elapsed seconds from task
  start to completion (all pipeline stages).
- **Token cost** (VAL-BENCH-004): total USD cost aggregated across all
  LLM calls (orchestrator + workers + reviewer). In deterministic mode
  (``skip_llm=True``) this is ``Decimal("0")`` because no LLMs are
  invoked; the field is still present and non-null.
- **Human interventions** (VAL-BENCH-005): count of human actions
  (approvals, rejections, manual edits) during the run, with a
  per-intervention log (timestamp + type).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any


@dataclass
class HumanIntervention:
    """A single human intervention recorded during a benchmark run.

    VAL-BENCH-005 requires each intervention to be logged with a
    timestamp and type.
    """

    timestamp: str  # ISO 8601
    type: str  # e.g. "feature_node_approval", "work_order_approval"
    actor: str
    entity_id: str | None = None
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "type": self.type,
            "actor": self.actor,
            "entity_id": self.entity_id,
            "detail": self.detail,
        }


@dataclass
class BenchmarkMetrics:
    """Metrics recorded for a single benchmark task run.

    All three required dimensions (VAL-BENCH-003/004/005) are captured
    here. The :func:`runner.run_benchmark_task` function populates this
    struct as the pipeline progresses.
    """

    wall_clock_time_seconds: float = 0.0
    total_token_cost: Decimal = field(default_factory=lambda: Decimal("0"))
    human_interventions: int = 0
    intervention_log: list[HumanIntervention] = field(default_factory=list)
    # Optional breakdown for the cost section of the report
    # (VAL-BENCH-010: cost breakdown by agent role).
    orchestrator_cost: Decimal = field(default_factory=lambda: Decimal("0"))
    worker_cost: Decimal = field(default_factory=lambda: Decimal("0"))
    reviewer_cost: Decimal = field(default_factory=lambda: Decimal("0"))
    # LLM call count + sub-task count for the coordination-overhead
    # section (VAL-BENCH-008).
    llm_call_count: int = 0
    sub_task_count: int = 0
    reviewer_iterations: int = 0
    # Coordination vs. execution time split (VAL-BENCH-008).
    coordination_time_seconds: float = 0.0
    execution_time_seconds: float = 0.0

    def add_intervention(self, intervention: HumanIntervention) -> None:
        self.intervention_log.append(intervention)
        self.human_interventions = len(self.intervention_log)

    def to_dict(self) -> dict[str, Any]:
        return {
            "wall_clock_time_seconds": self.wall_clock_time_seconds,
            "total_token_cost": str(self.total_token_cost),
            "human_interventions": self.human_interventions,
            "intervention_log": [i.to_dict() for i in self.intervention_log],
            "orchestrator_cost": str(self.orchestrator_cost),
            "worker_cost": str(self.worker_cost),
            "reviewer_cost": str(self.reviewer_cost),
            "llm_call_count": self.llm_call_count,
            "sub_task_count": self.sub_task_count,
            "reviewer_iterations": self.reviewer_iterations,
            "coordination_time_seconds": self.coordination_time_seconds,
            "execution_time_seconds": self.execution_time_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BenchmarkMetrics:
        return cls(
            wall_clock_time_seconds=float(data.get("wall_clock_time_seconds", 0.0)),
            total_token_cost=Decimal(str(data.get("total_token_cost", "0"))),
            human_interventions=int(data.get("human_interventions", 0)),
            intervention_log=[
                HumanIntervention(
                    timestamp=i.get("timestamp", ""),
                    type=i.get("type", ""),
                    actor=i.get("actor", ""),
                    entity_id=i.get("entity_id"),
                    detail=i.get("detail"),
                )
                for i in data.get("intervention_log", [])
            ],
            orchestrator_cost=Decimal(str(data.get("orchestrator_cost", "0"))),
            worker_cost=Decimal(str(data.get("worker_cost", "0"))),
            reviewer_cost=Decimal(str(data.get("reviewer_cost", "0"))),
            llm_call_count=int(data.get("llm_call_count", 0)),
            sub_task_count=int(data.get("sub_task_count", 0)),
            reviewer_iterations=int(data.get("reviewer_iterations", 0)),
            coordination_time_seconds=float(data.get("coordination_time_seconds", 0.0)),
            execution_time_seconds=float(data.get("execution_time_seconds", 0.0)),
        )


def now_iso() -> str:
    """Current UTC timestamp as ISO 8601 string (for intervention logs)."""
    return datetime.now(UTC).isoformat()

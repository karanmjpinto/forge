"""Pydantic v2 schemas for the Agent Runs API (M4 — Multi-Agent Execution)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AgentRunOut(BaseModel):
    """Response schema for a single Agent Run."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    work_order_id: UUID
    orchestrator_model: str
    worker_model: str
    reviewer_model: str
    diff: str | None = None
    status: str
    cost: Decimal | None = None
    duration_seconds: int | None = None
    temporal_workflow_id: str | None = None
    gitleaks_status: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # M6 governance: merge tracking for reverse trace (VAL-GOV-003).
    commit_hash: str | None = None
    merged_at: datetime | None = None
    merged_by: str | None = None


class AgentRunListItem(BaseModel):
    """Compact item for list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    work_order_id: UUID
    status: str
    gitleaks_status: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    commit_hash: str | None = None
    merged_at: datetime | None = None


class ExecuteRequest(BaseModel):
    """POST /api/work-orders/{id}/execute request body."""

    repo_path: str = Field(
        ...,
        description="Absolute path to the target repository to scan and execute against.",
    )
    actor: str = Field(
        default="system",
        min_length=1,
        description="Who triggered the execution (for audit events).",
    )


class ExecuteResponse(BaseModel):
    """Response from the execute endpoint.

    SECURITY: The ``gitleaks_result`` field is automatically redacted via
    a model validator to ensure raw secrets (``secret`` and ``match``
    fields in findings) are never exposed in the API response body,
    even if upstream code accidentally passes unredacted data.
    """

    agent_run: AgentRunOut
    gitleaks_result: dict[str, Any] | None = Field(
        default=None,
        description="Gitleaks pre-flight scan result (if available).",
    )
    security_work_order_id: UUID | None = Field(
        default=None,
        description=(
            "If gitleaks blocked execution, the ID of the security Work Order "
            "created for remediation."
        ),
    )

    @model_validator(mode="after")
    def _redact_gitleaks_secrets(self) -> ExecuteResponse:
        """Strip secret and match fields from gitleaks findings.

        Defense-in-depth: even if upstream serialization accidentally
        includes raw secret values, this validator ensures they are
        removed before the response is sent to the client. This protects
        against regressions where ``to_dict()`` is used instead of
        ``to_redacted_dict()``.
        """
        if self.gitleaks_result is None:
            return self

        findings = self.gitleaks_result.get("findings")
        if isinstance(findings, list):
            redacted: list[dict[str, Any]] = []
            for finding in findings:
                if isinstance(finding, dict):
                    redacted.append(
                        {
                            k: v
                            for k, v in finding.items()
                            if k not in ("secret", "match")
                        }
                    )
                else:
                    redacted.append(finding)
            self.gitleaks_result = {**self.gitleaks_result, "findings": redacted}

        return self

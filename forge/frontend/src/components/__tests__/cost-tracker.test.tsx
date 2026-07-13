import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { CostTracker } from "../cost-tracker";
import type { AuditEvent } from "@/lib/types";

const AUDIT_EVENTS_WITH_TOKENS: AuditEvent[] = [
  {
    id: 1,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "orchestrator_decomposed",
    actor: "agent:qwen2.5:32b",
    metadata: { tokens: { prompt: 500, completion: 200 } },
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: 2,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "worker_file_modified",
    actor: "agent:qwen2.5-coder",
    metadata: { tokens: { prompt: 300, completion: 100 } },
    created_at: "2026-01-01T00:01:00Z",
  },
];

describe("CostTracker", () => {
  it("displays total tokens aggregated from audit events", () => {
    render(
      <CostTracker
        cost="0.0500"
        durationSeconds={120}
        startedAt="2026-01-01T00:00:00Z"
        completedAt="2026-01-01T00:02:00Z"
        status="success"
        auditEvents={AUDIT_EVENTS_WITH_TOKENS}
      />,
    );
    // 500+200+300+100 = 1100
    expect(screen.getByText("1,100")).toBeInTheDocument();
  });

  it("displays cost in USD format", () => {
    render(
      <CostTracker
        cost="0.0500"
        durationSeconds={120}
        startedAt="2026-01-01T00:00:00Z"
        completedAt="2026-01-01T00:02:00Z"
        status="success"
        auditEvents={AUDIT_EVENTS_WITH_TOKENS}
      />,
    );
    expect(screen.getByText("$0.0500")).toBeInTheDocument();
  });

  it("displays duration in minutes and seconds", () => {
    render(
      <CostTracker
        cost="0.0500"
        durationSeconds={120}
        startedAt="2026-01-01T00:00:00Z"
        completedAt="2026-01-01T00:02:00Z"
        status="success"
        auditEvents={AUDIT_EVENTS_WITH_TOKENS}
      />,
    );
    expect(screen.getByText("2m 0s")).toBeInTheDocument();
  });

  it("displays status", () => {
    render(
      <CostTracker
        cost="0.0500"
        durationSeconds={120}
        startedAt="2026-01-01T00:00:00Z"
        completedAt="2026-01-01T00:02:00Z"
        status="success"
        auditEvents={AUDIT_EVENTS_WITH_TOKENS}
      />,
    );
    expect(screen.getByText("success")).toBeInTheDocument();
  });

  it("shows dash for null cost and duration", () => {
    render(
      <CostTracker
        cost={null}
        durationSeconds={null}
        startedAt={null}
        completedAt={null}
        status="pending"
        auditEvents={[]}
      />,
    );
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });

  it("handles token_count field in metadata", () => {
    const events: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "reviewer_critique",
        actor: "agent:deepseek-r1",
        metadata: { token_count: 250 },
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    render(
      <CostTracker
        cost="0.01"
        durationSeconds={30}
        startedAt="2026-01-01T00:00:00Z"
        completedAt="2026-01-01T00:00:30Z"
        status="success"
        auditEvents={events}
      />,
    );
    expect(screen.getByText("250")).toBeInTheDocument();
  });
});

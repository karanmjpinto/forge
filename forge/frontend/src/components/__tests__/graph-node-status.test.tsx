import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { GraphNodeStatus } from "../graph-node-status";
import type { AuditEvent } from "@/lib/types";

describe("GraphNodeStatus", () => {
  it("renders all pipeline node labels", () => {
    render(
      <GraphNodeStatus
        status="pending"
        gitleaksStatus={null}
        auditEvents={[]}
      />,
    );
    // Labels appear in both the stepper and the description, so use getAllByText
    expect(screen.getAllByText("Gitleaks Pre-flight").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Orchestrator Planning").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Worker Executing").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Reviewer Critiquing").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Completed").length).toBeGreaterThan(0);
  });

  it("shows gitleaks as current for pending run with no events", () => {
    render(
      <GraphNodeStatus
        status="pending"
        gitleaksStatus={null}
        auditEvents={[]}
      />,
    );
    // The description for the current node should be visible
    expect(
      screen.getByText(/Scanning target repo for secrets/i),
    ).toBeInTheDocument();
  });

  it("marks gitleaks as completed when gitleaks_pass event exists", () => {
    const events: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "gitleaks_pass",
        actor: "system:gitleaks",
        metadata: {},
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    render(
      <GraphNodeStatus
        status="running"
        gitleaksStatus="pass"
        auditEvents={events}
      />,
    );
    // Orchestrator should be the current node
    expect(
      screen.getByText(/Decomposing Work Order into sub-tasks/i),
    ).toBeInTheDocument();
  });

  it("shows completed state for successful run", () => {
    const events: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "run_completed",
        actor: "system",
        metadata: {},
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    render(
      <GraphNodeStatus
        status="success"
        gitleaksStatus="pass"
        auditEvents={events}
      />,
    );
    expect(
      screen.getByText(/Agent run finished/i),
    ).toBeInTheDocument();
  });

  it("shows gitleaks pre-flight as current for blocked run", () => {
    render(
      <GraphNodeStatus
        status="blocked"
        gitleaksStatus="fail"
        auditEvents={[]}
      />,
    );
    expect(
      screen.getByText(/Scanning target repo for secrets/i),
    ).toBeInTheDocument();
  });

  it("advances to worker when orchestrator and gitleaks completed", () => {
    const events: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "gitleaks_pass",
        actor: "system:gitleaks",
        metadata: {},
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: 2,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "orchestrator_decomposed",
        actor: "agent:qwen2.5:32b",
        metadata: {},
        created_at: "2026-01-01T00:01:00Z",
      },
    ];
    render(
      <GraphNodeStatus
        status="running"
        gitleaksStatus="pass"
        auditEvents={events}
      />,
    );
    expect(
      screen.getByText(/Worker agents implementing code/i),
    ).toBeInTheDocument();
  });

  it("advances to reviewer when worker completed", () => {
    const events: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "gitleaks_pass",
        actor: "system:gitleaks",
        metadata: {},
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: 2,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "orchestrator_decomposed",
        actor: "agent:qwen2.5:32b",
        metadata: {},
        created_at: "2026-01-01T00:01:00Z",
      },
      {
        id: 3,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "worker_completed",
        actor: "agent:qwen2.5-coder",
        metadata: {},
        created_at: "2026-01-01T00:02:00Z",
      },
    ];
    render(
      <GraphNodeStatus
        status="running"
        gitleaksStatus="pass"
        auditEvents={events}
      />,
    );
    expect(
      screen.getByText(/deepseek-r1 performing self-critique/i),
    ).toBeInTheDocument();
  });
});

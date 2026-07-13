import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { AuditTrail } from "../audit-trail";
import type { AuditEvent } from "@/lib/types";

const EVENTS: AuditEvent[] = [
  {
    id: 1,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "execution_started",
    actor: "system",
    metadata: {},
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: 2,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "gitleaks_pass",
    actor: "system:gitleaks",
    metadata: {},
    created_at: "2026-01-01T00:00:05Z",
  },
  {
    id: 3,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "orchestrator_decomposed",
    actor: "agent:qwen2.5:32b",
    metadata: {
      tokens: { prompt: 500, completion: 200 },
      sub_task: "Implement auth endpoint",
    },
    created_at: "2026-01-01T00:01:00Z",
  },
  {
    id: 4,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "worker_file_modified",
    actor: "agent:qwen2.5-coder",
    metadata: {
      file_path: "src/auth.py",
      file_action: "modified",
      tokens: { prompt: 300, completion: 150 },
    },
    created_at: "2026-01-01T00:02:00Z",
  },
  {
    id: 5,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "reviewer_critique",
    actor: "agent:deepseek-r1",
    metadata: {
      review_result: "approve",
      tokens: { prompt: 400, completion: 100 },
    },
    created_at: "2026-01-01T00:03:00Z",
  },
  {
    id: 6,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "run_completed",
    actor: "system",
    metadata: { cost: "0.0500" },
    created_at: "2026-01-01T00:04:00Z",
  },
];

describe("AuditTrail", () => {
  it("shows empty state when no events", () => {
    render(<AuditTrail events={[]} />);
    expect(
      screen.getByText(/No audit events recorded yet/i),
    ).toBeInTheDocument();
  });

  it("renders all events in the timeline", () => {
    render(<AuditTrail events={EVENTS} />);
    expect(screen.getByText("Execution Started")).toBeInTheDocument();
    expect(screen.getByText("Gitleaks Pre-flight Passed")).toBeInTheDocument();
    expect(
      screen.getByText("Orchestrator Decomposed Work Order"),
    ).toBeInTheDocument();
    expect(screen.getByText("Worker Modified File")).toBeInTheDocument();
    expect(screen.getByText("Reviewer Critique")).toBeInTheDocument();
    expect(screen.getByText("Agent Run Completed")).toBeInTheDocument();
  });

  it("shows actor for each event", () => {
    render(<AuditTrail events={EVENTS} />);
    // Actors are rendered in font-mono text elements
    expect(screen.getByText("system:gitleaks")).toBeInTheDocument();
    expect(screen.getByText("agent:qwen2.5:32b")).toBeInTheDocument();
    expect(screen.getByText("agent:qwen2.5-coder")).toBeInTheDocument();
    expect(screen.getByText("agent:deepseek-r1")).toBeInTheDocument();
  });

  it("shows file path summary for worker_file_modified events", () => {
    render(<AuditTrail events={EVENTS} />);
    expect(screen.getByText(/modified: src\/auth\.py/i)).toBeInTheDocument();
  });

  it("shows token count in metadata summary", () => {
    render(<AuditTrail events={EVENTS} />);
    // Orchestrator: 500+200=700 tokens
    expect(screen.getByText(/700 tokens/i)).toBeInTheDocument();
  });

  it("shows review result in metadata summary", () => {
    render(<AuditTrail events={EVENTS} />);
    expect(screen.getByText(/review: approve/i)).toBeInTheDocument();
  });

  it("shows cost in run_completed metadata summary", () => {
    render(<AuditTrail events={EVENTS} />);
    expect(screen.getByText(/cost: 0.0500/i)).toBeInTheDocument();
  });

  it("shows gitleaks fail with correct styling", () => {
    const failEvents: AuditEvent[] = [
      {
        id: 1,
        entity_type: "agent_run",
        entity_id: "run-1",
        action: "gitleaks_fail",
        actor: "system:gitleaks",
        metadata: { findings_count: 3 },
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    render(<AuditTrail events={failEvents} />);
    expect(screen.getByText("Gitleaks Pre-flight Failed")).toBeInTheDocument();
    expect(screen.getByText(/3 secret\(s\) found/i)).toBeInTheDocument();
  });
});

import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AgentRunDetail } from "../agent-run-detail";

const { getAgentRun, getWorkOrder, listAuditEvents } = vi.hoisted(() => ({
  getAgentRun: vi.fn(),
  getWorkOrder: vi.fn(),
  listAuditEvents: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  getAgentRun,
  getWorkOrder,
  listAuditEvents,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchInterval: false, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  return <QueryClientProvider client={client}>{node}</QueryClientProvider>;
}

const SUCCESS_RUN = {
  id: "run-1",
  work_order_id: "wo-1",
  orchestrator_model: "qwen2.5:32b",
  worker_model: "qwen2.5-coder",
  reviewer_model: "deepseek-r1",
  diff: "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,3 +1,4 @@\n def hello():\n-  print(\"old\")\n+  print(\"new\")\n+  return True\n",
  status: "success",
  cost: "0.0500",
  duration_seconds: 120,
  temporal_workflow_id: "wf-12345",
  gitleaks_status: "pass",
  started_at: "2026-01-01T00:00:00Z",
  completed_at: "2026-01-01T00:02:00Z",
};

const WORK_ORDER = {
  id: "wo-1",
  feature_node_id: "fn-1",
  title: "Implement auth endpoint",
  implementation_plan: "Add login route",
  acceptance_criteria: ["Should return 200"],
  files_to_touch: ["src/auth.py"],
  status: "in_progress",
  assigned_agent_run_id: "run-1",
  created_at: "2026-01-01T00:00:00Z",
};

const AUDIT_EVENTS = [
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
    metadata: { tokens: { prompt: 500, completion: 200 } },
    created_at: "2026-01-01T00:01:00Z",
  },
  {
    id: 4,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "worker_file_modified",
    actor: "agent:qwen2.5-coder",
    metadata: {
      file_path: "src/app.py",
      file_action: "modified",
      tokens: { prompt: 300, completion: 100 },
    },
    created_at: "2026-01-01T00:02:00Z",
  },
  {
    id: 5,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "reviewer_critique",
    actor: "agent:deepseek-r1",
    metadata: { review_result: "approve" },
    created_at: "2026-01-01T00:02:30Z",
  },
  {
    id: 6,
    entity_type: "agent_run",
    entity_id: "run-1",
    action: "run_completed",
    actor: "system",
    metadata: { cost: "0.0500" },
    created_at: "2026-01-01T00:02:00Z",
  },
];

describe("AgentRunDetail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getWorkOrder.mockResolvedValue(WORK_ORDER);
    listAuditEvents.mockResolvedValue(AUDIT_EVENTS);
  });

  it("renders the agent run title from the parent work order", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      // Title appears as h1 heading and in the Work Order link
      expect(screen.getByRole("heading", { name: "Implement auth endpoint" })).toBeInTheDocument();
    });
  });

  it("shows status badge (VAL-EXEC-012)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      // Status appears in the badge and in the CostTracker status card
      expect(screen.getAllByText("success").length).toBeGreaterThan(0);
    });
  });

  it("shows model routing information (VAL-EXEC-013)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("qwen2.5:32b")).toBeInTheDocument();
      expect(screen.getByText("qwen2.5-coder")).toBeInTheDocument();
      expect(screen.getByText("deepseek-r1")).toBeInTheDocument();
    });
  });

  it("shows cost tracking widgets (VAL-EXEC-013)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("Cost Tracking")).toBeInTheDocument();
      expect(screen.getByText("$0.0500")).toBeInTheDocument();
      expect(screen.getByText("2m 0s")).toBeInTheDocument();
    });
  });

  it("shows diff output with syntax highlighting (VAL-EXEC-014)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("Diff / PR Output")).toBeInTheDocument();
    });
    expect(screen.getByText("src/app.py")).toBeInTheDocument();
  });

  it("shows audit trail with all events (VAL-EXEC-015)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("Audit Trail")).toBeInTheDocument();
      expect(screen.getByText("Execution Started")).toBeInTheDocument();
      expect(screen.getByText("Gitleaks Pre-flight Passed")).toBeInTheDocument();
      expect(
        screen.getByText("Orchestrator Decomposed Work Order"),
      ).toBeInTheDocument();
      expect(screen.getByText("Worker Modified File")).toBeInTheDocument();
      expect(screen.getByText("Reviewer Critique")).toBeInTheDocument();
      expect(screen.getByText("Agent Run Completed")).toBeInTheDocument();
    });
  });

  it("shows execution pipeline graph nodes (VAL-EXEC-012)", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("Execution Pipeline")).toBeInTheDocument();
      // Node labels appear in the stepper and possibly in the description
      expect(screen.getAllByText("Gitleaks Pre-flight").length).toBeGreaterThan(0);
      expect(screen.getAllByText("Orchestrator Planning").length).toBeGreaterThan(0);
      expect(screen.getAllByText("Worker Executing").length).toBeGreaterThan(0);
      expect(screen.getAllByText("Reviewer Critiquing").length).toBeGreaterThan(0);
    });
  });

  it("shows Temporal workflow ID", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText("wf-12345")).toBeInTheDocument();
    });
  });

  it("shows error state when agent run not found", async () => {
    getAgentRun.mockRejectedValue(new Error("not found"));
    render(withProviders(<AgentRunDetail id="bad-id" />));
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load agent run/i),
      ).toBeInTheDocument();
    });
  });

  it("shows blocked state for gitleaks-blocked runs", async () => {
    getAgentRun.mockResolvedValue({
      ...SUCCESS_RUN,
      status: "blocked",
      gitleaks_status: "fail",
      diff: null,
    });
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(
        screen.getByText(/Execution was blocked by Gitleaks/i),
      ).toBeInTheDocument();
    });
  });

  it("shows in-progress state for running runs", async () => {
    getAgentRun.mockResolvedValue({
      ...SUCCESS_RUN,
      status: "running",
      diff: null,
      cost: null,
      duration_seconds: null,
      completed_at: null,
    });
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      expect(screen.getByText(/Agent run in progress/i)).toBeInTheDocument();
    });
  });

  it("shows work order link in execution details", async () => {
    getAgentRun.mockResolvedValue(SUCCESS_RUN);
    render(withProviders(<AgentRunDetail id="run-1" />));
    await waitFor(() => {
      // The WO link is in the Execution Details section
      const links = screen.getAllByRole("link", {
        name: "Implement auth endpoint",
      });
      const woLink = links.find((l) => l.getAttribute("href") === "/work-orders/wo-1");
      expect(woLink).toBeDefined();
    });
  });
});

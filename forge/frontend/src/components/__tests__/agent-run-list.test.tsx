import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AgentRunList } from "../agent-run-list";

const { listAgentRuns, listWorkOrders } = vi.hoisted(() => ({
  listAgentRuns: vi.fn(),
  listWorkOrders: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listAgentRuns,
  listWorkOrders,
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

const RUNS = [
  {
    id: "run-1",
    work_order_id: "wo-1",
    status: "success",
    gitleaks_status: "pass",
    started_at: "2026-01-01T00:00:00Z",
    completed_at: "2026-01-01T00:05:00Z",
  },
  {
    id: "run-2",
    work_order_id: "wo-2",
    status: "running",
    gitleaks_status: "pass",
    started_at: "2026-01-02T00:00:00Z",
    completed_at: null,
  },
  {
    id: "run-3",
    work_order_id: "wo-3",
    status: "blocked",
    gitleaks_status: "fail",
    started_at: "2026-01-03T00:00:00Z",
    completed_at: null,
  },
];

const WORK_ORDERS = [
  {
    id: "wo-1",
    feature_node_id: "fn-1",
    title: "Implement auth endpoint",
    status: "in_progress",
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "wo-2",
    feature_node_id: "fn-2",
    title: "Add audit log table",
    status: "in_progress",
    created_at: "2026-01-02T00:00:00Z",
  },
  {
    id: "wo-3",
    feature_node_id: "fn-3",
    title: "Fix security issue",
    status: "pending",
    created_at: "2026-01-03T00:00:00Z",
  },
];

describe("AgentRunList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listWorkOrders.mockResolvedValue(WORK_ORDERS);
  });

  it("renders agent run rows with status (VAL-EXEC-012)", async () => {
    listAgentRuns.mockResolvedValue(RUNS);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      // Title appears in both the main link and WO reference link
      expect(screen.getAllByText("Implement auth endpoint").length).toBeGreaterThan(0);
    });
    expect(screen.getByText("success")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByText("blocked")).toBeInTheDocument();
  });

  it("each list item links to its detail view", async () => {
    listAgentRuns.mockResolvedValue(RUNS);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(screen.getAllByText("Implement auth endpoint").length).toBeGreaterThan(0);
    });
    // The detail link has href /agents/run-1
    const links = screen.getAllByRole("link", {
      name: "Implement auth endpoint",
    });
    const detailLink = links.find((l) => l.getAttribute("href") === "/agents/run-1");
    expect(detailLink).toBeDefined();
  });

  it("shows gitleaks status badges", async () => {
    listAgentRuns.mockResolvedValue(RUNS);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      // Two runs have "pass" and one has "fail"
      expect(screen.getAllByText("gitleaks: pass").length).toBe(2);
      expect(screen.getByText("gitleaks: fail")).toBeInTheDocument();
    });
  });

  it("shows Work Order reference as a link", async () => {
    listAgentRuns.mockResolvedValue(RUNS);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(screen.getAllByText("Add audit log table").length).toBeGreaterThan(0);
    });
    // The WO link should point to the work order detail page
    const links = screen.getAllByRole("link", {
      name: "Add audit log table",
    });
    const woLink = links.find((l) => l.getAttribute("href") === "/work-orders/wo-2");
    expect(woLink).toBeDefined();
  });

  it("falls back to truncated work order id when title unavailable", async () => {
    listAgentRuns.mockResolvedValue([
      {
        id: "run-4",
        work_order_id: "abc12345-0000-0000-0000-000000000000",
        status: "pending",
        gitleaks_status: null,
        started_at: null,
        completed_at: null,
      },
    ]);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(screen.getByText("abc12345")).toBeInTheDocument();
    });
  });

  it("shows empty state when no agent runs exist", async () => {
    listAgentRuns.mockResolvedValue([]);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(screen.getByText(/No Agent Runs yet/i)).toBeInTheDocument();
    });
  });

  it("shows error state when the API fails", async () => {
    listAgentRuns.mockRejectedValue(new Error("boom"));
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load agent runs/i),
      ).toBeInTheDocument();
    });
  });

  it("shows auto-refresh indicator", async () => {
    listAgentRuns.mockResolvedValue(RUNS);
    render(withProviders(<AgentRunList />));
    await waitFor(() => {
      expect(screen.getByText(/auto-refreshing/i)).toBeInTheDocument();
    });
  });
});

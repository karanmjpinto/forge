import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { WorkOrderDetail } from "../work-order-detail";

const { getWorkOrder, getFeatureNode } = vi.hoisted(() => ({
  getWorkOrder: vi.fn(),
  getFeatureNode: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  getWorkOrder,
  getFeatureNode,
}));

// Mock CommentList to avoid Yjs/comments API calls in tests.
vi.mock("@/components/collab/comment-list", () => ({
  CommentList: () => null,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const WO = {
  id: "wo-1",
  feature_node_id: "fn-1",
  title: "Implement login endpoint",
  implementation_plan:
    "1. Add POST /auth/login route\n2. Validate credentials\n3. Issue JWT",
  acceptance_criteria: [
    "Returns 200 on valid credentials",
    "Returns 401 on invalid credentials",
  ],
  files_to_touch: ["backend/auth.py", "backend/auth_test.py", "backend/main.py"],
  status: "pending",
  assigned_agent_run_id: null,
  created_at: "2026-01-01T00:00:00Z",
};

const NODE = {
  id: "fn-1",
  parent_id: null,
  requirement_id: "req-1",
  name: "Auth Service",
  description: "Users can log in.",
  architectural_notes: "Use JWT.",
  dependencies: [],
  status: "approved",
  created_at: "2026-01-01T00:00:00Z",
  approved_by: "rev@forge.local",
  approved_at: "2026-01-02T00:00:00Z",
};

describe("WorkOrderDetail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getFeatureNode.mockResolvedValue(NODE);
  });

  it("renders all required fields (VAL-WORKORDER-011)", async () => {
    getWorkOrder.mockResolvedValue(WO);
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(screen.getByText("Implement login endpoint")).toBeInTheDocument();
    });
    // implementation_plan
    expect(
      screen.getByText(/Add POST \/auth\/login route/),
    ).toBeInTheDocument();
    // files_to_touch
    expect(screen.getByText("backend/auth.py")).toBeInTheDocument();
    expect(screen.getByText("backend/auth_test.py")).toBeInTheDocument();
    expect(screen.getByText("backend/main.py")).toBeInTheDocument();
    // acceptance_criteria
    expect(
      screen.getByText("Returns 200 on valid credentials"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Returns 401 on invalid credentials"),
    ).toBeInTheDocument();
  });

  it("renders a parent Feature Node link (VAL-WORKORDER-011)", async () => {
    getWorkOrder.mockResolvedValue(WO);
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: "Auth Service" }),
    ).toHaveAttribute("href", "/blueprints/fn-1");
  });

  it("falls back to feature node id when node name unavailable", async () => {
    getWorkOrder.mockResolvedValue(WO);
    getFeatureNode.mockRejectedValue(new Error("not found"));
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(screen.getByText("fn-1")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: "fn-1" }),
    ).toHaveAttribute("href", "/blueprints/fn-1");
  });

  it("shows a back-to-list link", async () => {
    getWorkOrder.mockResolvedValue(WO);
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(screen.getByText(/Back to list/i)).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Back to list/i }),
    ).toHaveAttribute("href", "/work-orders");
  });

  it("handles empty files_to_touch (greenfield)", async () => {
    getWorkOrder.mockResolvedValue({ ...WO, files_to_touch: [] });
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(
        screen.getByText(/No files identified/i),
      ).toBeInTheDocument();
    });
  });

  it("handles empty acceptance_criteria", async () => {
    getWorkOrder.mockResolvedValue({ ...WO, acceptance_criteria: [] });
    render(withProviders(<WorkOrderDetail id="wo-1" />));
    await waitFor(() => {
      expect(
        screen.getByText(/No acceptance criteria recorded/i),
      ).toBeInTheDocument();
    });
  });

  it("shows error state when work order does not exist", async () => {
    getWorkOrder.mockRejectedValue(new Error("not found"));
    render(withProviders(<WorkOrderDetail id="missing" />));
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load work order/i),
      ).toBeInTheDocument();
    });
  });
});

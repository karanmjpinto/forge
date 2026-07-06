import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { WorkOrderList } from "../work-order-list";

const { listWorkOrders, listFeatureNodes } = vi.hoisted(() => ({
  listWorkOrders: vi.fn(),
  listFeatureNodes: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listWorkOrders,
  listFeatureNodes,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const WOS = [
  {
    id: "wo-1",
    feature_node_id: "fn-1",
    title: "Implement login endpoint",
    status: "pending",
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "wo-2",
    feature_node_id: "fn-2",
    title: "Add audit log table",
    status: "done",
    created_at: "2026-02-01T00:00:00Z",
  },
];

const NODES = [
  {
    id: "fn-1",
    parent_id: null,
    requirement_id: "req-1",
    name: "Auth Service",
    status: "approved",
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "fn-2",
    parent_id: null,
    requirement_id: "req-2",
    name: "Audit Layer",
    status: "approved",
    created_at: "2026-02-01T00:00:00Z",
  },
];

describe("WorkOrderList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listFeatureNodes.mockResolvedValue(NODES);
  });

  it("renders Work Order rows with title and status (VAL-WORKORDER-012)", async () => {
    listWorkOrders.mockResolvedValue(WOS);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText("Implement login endpoint")).toBeInTheDocument();
      expect(screen.getByText("Add audit log table")).toBeInTheDocument();
    });
    expect(screen.getByText("pending")).toBeInTheDocument();
    expect(screen.getByText("done")).toBeInTheDocument();
  });

  it("each list item links to its detail view", async () => {
    listWorkOrders.mockResolvedValue(WOS);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText("Implement login endpoint")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: "Implement login endpoint" }),
    ).toHaveAttribute("href", "/work-orders/wo-1");
  });

  it("shows parent Feature Node reference as a link to the blueprint", async () => {
    listWorkOrders.mockResolvedValue(WOS);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: "Auth Service" }),
    ).toHaveAttribute("href", "/blueprints/fn-1");
  });

  it("falls back to truncated feature node id when name is unavailable", async () => {
    listWorkOrders.mockResolvedValue([
      {
        id: "wo-3",
        feature_node_id: "abc12345-0000-0000-0000-000000000000",
        title: "Orphan WO",
        status: "pending",
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText("Orphan WO")).toBeInTheDocument();
    });
    expect(screen.getByText("abc12345")).toBeInTheDocument();
  });

  it("shows empty state when no work orders exist", async () => {
    listWorkOrders.mockResolvedValue([]);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText(/No Work Orders found/i)).toBeInTheDocument();
    });
  });

  it("filters work orders by status when a filter is selected", async () => {
    listWorkOrders.mockResolvedValue(WOS);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText("Implement login endpoint")).toBeInTheDocument();
    });
    // Select "done" filter
    const select = screen.getByRole("combobox", { name: /Filter by status/i });
    fireEvent.change(select, { target: { value: "done" } });
    await waitFor(() => {
      expect(listWorkOrders).toHaveBeenCalledWith({ status: "done" });
    });
  });

  it("requests unfiltered list when filter is 'all'", async () => {
    listWorkOrders.mockResolvedValue(WOS);
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(listWorkOrders).toHaveBeenCalledWith({});
    });
  });

  it("shows error state when the API fails", async () => {
    listWorkOrders.mockRejectedValue(new Error("boom"));
    render(withProviders(<WorkOrderList />));
    await waitFor(() => {
      expect(screen.getByText(/Failed to load work orders/i)).toBeInTheDocument();
    });
  });
});

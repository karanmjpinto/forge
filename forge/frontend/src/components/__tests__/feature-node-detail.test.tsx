import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FeatureNodeDetail } from "../feature-node-detail";

const { getFeatureNode, listAuditEvents } = vi.hoisted(() => ({
  getFeatureNode: vi.fn(),
  listAuditEvents: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ getFeatureNode, listAuditEvents }));

// Mock collab components to avoid Yjs WebSocket connections in tests.
vi.mock("@/components/collab/comment-list", () => ({
  CommentList: () => null,
}));
vi.mock("@/components/collab/collaborative-feature-node", () => ({
  CollaborativeArchitecturalNotes: ({
    initialNotes,
  }: {
    nodeId: string;
    initialNotes: string;
  }) => (
    <div data-testid="arch-notes">{initialNotes || "—"}</div>
  ),
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const NODE = {
  id: "fn-1",
  parent_id: "fn-parent",
  requirement_id: "req-1",
  name: "Login Flow",
  description: "Users can log in with email and password.",
  architectural_notes: "Use JWT stored in httpOnly cookies.",
  dependencies: ["fn-parent", "fn-other"],
  status: "approved",
  created_at: "2026-01-01T00:00:00Z",
  approved_by: "reviewer@forge.local",
  approved_at: "2026-01-02T12:00:00Z",
};

describe("FeatureNodeDetail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders all stored fields (VAL-BLUEPRINT-010)", async () => {
    getFeatureNode.mockResolvedValue(NODE);
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail id="fn-1" />));
    await waitFor(() => {
      expect(screen.getByText("Login Flow")).toBeInTheDocument();
    });
    // Description
    expect(
      screen.getByText("Users can log in with email and password."),
    ).toBeInTheDocument();
    // Architectural notes
    expect(
      screen.getByText("Use JWT stored in httpOnly cookies."),
    ).toBeInTheDocument();
    // Status
    expect(screen.getByText("Approved")).toBeInTheDocument();
    // Approved by
    expect(screen.getByText("reviewer@forge.local")).toBeInTheDocument();
    // Parent PRD link
    expect(
      screen.getByRole("link", { name: "req-1" }),
    ).toHaveAttribute("href", "/requirements/req-1");
    // Parent node link (only one — dependencies use a separate list, but
    // fn-parent appears as both a dependency and the parent_node link).
    // Use getAllByRole to confirm at least one link to /blueprints/fn-parent.
    const parentLinks = screen.getAllByRole("link", { name: "fn-parent" });
    expect(parentLinks.length).toBeGreaterThanOrEqual(1);
    expect(parentLinks.some((l) => l.getAttribute("href") === "/blueprints/fn-parent")).toBe(true);
    // Dependency link to fn-other
    expect(
      screen.getByRole("link", { name: "fn-other" }),
    ).toHaveAttribute("href", "/blueprints/fn-other");
  });

  it("shows approval metadata (who, when) — VAL-BLUEPRINT-016", async () => {
    getFeatureNode.mockResolvedValue(NODE);
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail id="fn-1" />));
    await waitFor(() => {
      expect(screen.getByText("reviewer@forge.local")).toBeInTheDocument();
    });
    // Approved At label is present
    expect(screen.getByText("Approved At")).toBeInTheDocument();
  });

  it("shows audit events for approval and rejection (VAL-BLUEPRINT-017)", async () => {
    getFeatureNode.mockResolvedValue(NODE);
    listAuditEvents.mockResolvedValue([
      {
        id: 1,
        entity_type: "feature_node",
        entity_id: "fn-1",
        action: "approved",
        actor: "reviewer@forge.local",
        metadata: { thread_id: "t1" },
        created_at: "2026-01-02T12:00:00Z",
      },
      {
        id: 2,
        entity_type: "feature_node",
        entity_id: "fn-1",
        action: "rejected",
        actor: "reviewer@forge.local",
        metadata: { thread_id: "t2" },
        created_at: "2026-01-03T12:00:00Z",
      },
    ]);
    render(withProviders(<FeatureNodeDetail id="fn-1" />));
    // Wait for the audit rows to render (the "rejected" action only
    // appears in the audit list, not in the status badge which shows
    // "Rejected" capitalized for a rejected node, but here the node is
    // approved, so the only lowercase "rejected" is the audit row).
    await waitFor(() => {
      expect(screen.getByText("rejected")).toBeInTheDocument();
    });
    // Confirm both audit rows exist — "approved" action appears in the
    // audit list (lowercase) distinct from the "Approved" status badge.
    expect(screen.getByText("approved")).toBeInTheDocument();
  });

  it("renders a back-to-tree link", async () => {
    getFeatureNode.mockResolvedValue(NODE);
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail id="fn-1" />));
    await waitFor(() => {
      expect(screen.getByText(/Back to tree/i)).toBeInTheDocument();
    });
  });

  it("shows error state when node does not exist", async () => {
    getFeatureNode.mockRejectedValue(new Error("not found"));
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail id="missing" />));
    await waitFor(() => {
      expect(screen.getByText(/Failed to load feature node/i)).toBeInTheDocument();
    });
  });

  it("handles node with no dependencies and no approval metadata", async () => {
    getFeatureNode.mockResolvedValue({
      ...NODE,
      dependencies: [],
      approved_by: null,
      approved_at: null,
      status: "proposed",
    });
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail id="fn-1" />));
    await waitFor(() => {
      expect(screen.getByText("Login Flow")).toBeInTheDocument();
    });
    expect(screen.getByText("None")).toBeInTheDocument();
    expect(screen.getByText("Proposed")).toBeInTheDocument();
  });

  it("renders a preloaded node without fetching", async () => {
    getFeatureNode.mockResolvedValue(NODE);
    listAuditEvents.mockResolvedValue([]);
    render(withProviders(<FeatureNodeDetail node={NODE} />));
    // Node name should be visible immediately (synchronous)
    expect(screen.getByText("Login Flow")).toBeInTheDocument();
    // getFeatureNode should not be called because we passed a preloaded node
    expect(getFeatureNode).not.toHaveBeenCalled();
  });
});

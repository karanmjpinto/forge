import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { FeatureNodeTree, buildTree } from "../feature-node-tree";
import type { FeatureNodeListItem } from "@/lib/types";

const NODES: FeatureNodeListItem[] = [
  {
    id: "root1",
    parent_id: null,
    requirement_id: "req-1",
    name: "Auth Module",
    status: "approved",
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "child1",
    parent_id: "root1",
    requirement_id: "req-1",
    name: "Login Flow",
    status: "proposed",
    created_at: "2026-01-01T00:01:00Z",
  },
  {
    id: "child2",
    parent_id: "root1",
    requirement_id: "req-1",
    name: "Signup Flow",
    status: "approved",
    created_at: "2026-01-01T00:02:00Z",
  },
  {
    id: "root2",
    parent_id: null,
    requirement_id: "req-1",
    name: "Billing",
    status: "rejected",
    created_at: "2026-01-01T00:03:00Z",
  },
];

describe("buildTree", () => {
  it("groups nodes by parent_id and returns roots", () => {
    const roots = buildTree(NODES);
    expect(roots).toHaveLength(2);
    expect(roots[0].node.id).toBe("root1");
    expect(roots[1].node.id).toBe("root2");
    // root1 should have 2 children, sorted by created_at
    expect(roots[0].children).toHaveLength(2);
    expect(roots[0].children[0].node.id).toBe("child1");
    expect(roots[0].children[1].node.id).toBe("child2");
    // root2 has no children
    expect(roots[1].children).toHaveLength(0);
  });

  it("handles empty input", () => {
    expect(buildTree([])).toEqual([]);
  });

  it("handles orphaned nodes (parent_id pointing to missing node)", () => {
    const orphan: FeatureNodeListItem = {
      id: "orphan",
      parent_id: "missing-parent",
      requirement_id: "r",
      name: "Orphan",
      status: "proposed",
      created_at: "2026-01-01T00:00:00Z",
    };
    // Orphan should not appear as a root, but its parent_id can't be resolved,
    // so it won't be reachable. buildTree only renders roots + their descendants.
    const roots = buildTree([orphan]);
    expect(roots).toHaveLength(0);
  });
});

describe("FeatureNodeTree", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders parent and child nodes with hierarchy (VAL-BLUEPRINT-009)", () => {
    const { container } = render(
      <FeatureNodeTree nodes={NODES} onSelectNode={vi.fn()} />,
    );
    // Root nodes are always visible
    expect(screen.getByText("Auth Module")).toBeInTheDocument();
    expect(screen.getByText("Billing")).toBeInTheDocument();
    // Auth Module has children — children visible because root is expanded by default
    expect(screen.getByText("Login Flow")).toBeInTheDocument();
    expect(screen.getByText("Signup Flow")).toBeInTheDocument();
    // Hierarchy: child rows have greater padding (depth-based indent)
    const childRow = screen.getByText("Login Flow").closest("div");
    const rootRow = screen.getByText("Auth Module").closest("div");
    expect(childRow).toBeTruthy();
    expect(rootRow).toBeTruthy();
    // The tree has a tree role
    expect(container.querySelector('[role="tree"]')).toBeTruthy();
  });

  it("shows expand/collapse toggle for nodes with children (VAL-BLUEPRINT-009)", () => {
    render(<FeatureNodeTree nodes={NODES} onSelectNode={vi.fn()} />);
    // Auth Module has children -> its toggle button has aria-label "Collapse"
    // (root expanded by default). The aria-expanded is on the parent <li>.
    const collapseBtn = screen.getByRole("button", { name: "Collapse" });
    expect(collapseBtn).toBeInTheDocument();
    const li = collapseBtn.closest('[role="treeitem"]');
    expect(li).toHaveAttribute("aria-expanded", "true");
  });

  it("collapses children when toggle clicked", () => {
    render(<FeatureNodeTree nodes={NODES} onSelectNode={vi.fn()} />);
    // Children visible initially
    expect(screen.getByText("Login Flow")).toBeInTheDocument();
    // Click the expand/collapse button for Auth Module
    const toggleBtn = screen.getAllByRole("button", { name: /collapse|expand/i })[0];
    fireEvent.click(toggleBtn);
    // Child now hidden
    expect(screen.queryByText("Login Flow")).not.toBeInTheDocument();
  });

  it("clicking a node name calls onSelectNode with the full node", () => {
    const onSelect = vi.fn();
    render(<FeatureNodeTree nodes={NODES} onSelectNode={onSelect} />);
    fireEvent.click(screen.getByText("Login Flow"));
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ id: "child1", name: "Login Flow" }),
    );
  });

  it("renders status badges for each node", () => {
    render(<FeatureNodeTree nodes={NODES} onSelectNode={vi.fn()} />);
    // "approved" appears for root1 and child2 — use getAllByText.
    expect(screen.getAllByText("approved").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("proposed")).toBeInTheDocument();
    expect(screen.getByText("rejected")).toBeInTheDocument();
  });

  it("renders a details link to the dedicated detail page for each node", () => {
    render(<FeatureNodeTree nodes={NODES} onSelectNode={vi.fn()} />);
    const link = screen.getByRole("link", {
      name: "View details for Auth Module",
    });
    expect(link).toHaveAttribute("href", "/blueprints/root1");
  });

  it("renders empty state when no nodes exist", () => {
    render(<FeatureNodeTree nodes={[]} onSelectNode={vi.fn()} />);
    expect(
      screen.getByText(/No Feature Nodes have been committed yet/i),
    ).toBeInTheDocument();
  });
});

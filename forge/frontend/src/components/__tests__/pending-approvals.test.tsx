import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PendingApprovals } from "../pending-approvals";

const {
  listWorkOrders,
  listApprovalGates,
  approveWorkOrder,
  rejectWorkOrder,
} = vi.hoisted(() => ({
  listWorkOrders: vi.fn(),
  listApprovalGates: vi.fn(),
  approveWorkOrder: vi.fn(),
  rejectWorkOrder: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listWorkOrders,
  listApprovalGates,
  approveWorkOrder,
  rejectWorkOrder,
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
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

const PENDING = [
  {
    id: "wo-1",
    feature_node_id: "fn-1",
    title: "Fix validation failure: diff",
    status: "pending",
    created_at: "2026-07-20T14:01:18Z",
  },
  {
    id: "wo-2",
    feature_node_id: "fn-1",
    title: "Fix failing test(s): ",
    status: "pending",
    created_at: "2026-07-20T13:59:08Z",
  },
];

const GATES_ENABLED = [
  {
    id: "gate-1",
    branch: "main",
    enabled: true,
    require_sign_off: true,
    updated_by: "admin@forge.test",
    created_at: "2026-07-20T14:28:34Z",
    updated_at: "2026-07-20T14:28:47Z",
  },
];

describe("PendingApprovals (VAL-GOV-008)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listWorkOrders.mockResolvedValue(PENDING);
    listApprovalGates.mockResolvedValue(GATES_ENABLED);
  });

  it("renders the pending approvals section with a heading", async () => {
    render(withProviders(<PendingApprovals />));
    expect(screen.getByText("Pending Approvals")).toBeInTheDocument();
    await waitFor(() => expect(listWorkOrders).toHaveBeenCalled());
  });

  it("lists pending Work Orders with approve and reject buttons", async () => {
    render(withProviders(<PendingApprovals />));
    await screen.findByText("Fix validation failure: diff");
    expect(await screen.findByText(/Fix failing test/i)).toBeInTheDocument();
    const approveButtons = screen.getAllByRole("button", { name: /^Approve$/ });
    const rejectButtons = screen.getAllByRole("button", { name: /^Reject$/ });
    expect(approveButtons.length).toBe(2);
    expect(rejectButtons.length).toBe(2);
  });

  it("shows the gate-blocked indicator when a sign-off gate is enabled", async () => {
    render(withProviders(<PendingApprovals />));
    // Each pending Work Order row renders a "gate: blocked" indicator.
    const indicators = await screen.findAllByText(/gate: blocked/i);
    expect(indicators.length).toBe(PENDING.length);
  });

  it("shows no-gate message when no sign-off gate is enabled", async () => {
    listApprovalGates.mockResolvedValue([
      {
        id: "gate-1",
        branch: "main",
        enabled: false,
        require_sign_off: false,
        updated_by: "admin@forge.test",
        created_at: "2026-07-20T14:28:34Z",
        updated_at: "2026-07-20T14:28:47Z",
      },
    ]);
    render(withProviders(<PendingApprovals />));
    await waitFor(() =>
      expect(
        screen.getByText(/No approval gate is currently enabled/i),
      ).toBeInTheDocument(),
    );
  });

  it("shows empty state when no Work Orders are pending", async () => {
    listWorkOrders.mockResolvedValue([]);
    render(withProviders(<PendingApprovals />));
    await waitFor(() =>
      expect(
        screen.getByText(/No Work Orders are currently pending approval/i),
      ).toBeInTheDocument(),
    );
  });

  it("calls approveWorkOrder when Approve is clicked", async () => {
    approveWorkOrder.mockResolvedValue({ ...PENDING[0], status: "approved" });
    render(withProviders(<PendingApprovals />));
    await screen.findByText("Fix validation failure: diff");
    const approveButtons = screen.getAllByRole("button", { name: /^Approve$/ });
    fireEvent.click(approveButtons[0]);
    await waitFor(() => expect(approveWorkOrder).toHaveBeenCalled());
    const call = approveWorkOrder.mock.calls[0];
    expect(call[0]).toBe("wo-1");
    expect(call[1].actor).toBe("admin@forge.test");
    expect(call[1].branch).toBe("main");
  });

  it("calls rejectWorkOrder when Reject is clicked", async () => {
    rejectWorkOrder.mockResolvedValue({ ...PENDING[1], status: "failed" });
    render(withProviders(<PendingApprovals />));
    await screen.findByText(/Fix failing test/i);
    const rejectButtons = screen.getAllByRole("button", { name: /^Reject$/ });
    fireEvent.click(rejectButtons[1]);
    await waitFor(() => expect(rejectWorkOrder).toHaveBeenCalled());
    const call = rejectWorkOrder.mock.calls[0];
    expect(call[0]).toBe("wo-2");
    expect(call[1]).toBe("admin@forge.test");
  });

  it("links to /settings for gate rule configuration", async () => {
    render(withProviders(<PendingApprovals />));
    await waitFor(() => expect(listApprovalGates).toHaveBeenCalled());
    const settingsLink = screen.getByRole("link", {
      name: /Configure gate rules/i,
    });
    expect(settingsLink).toHaveAttribute("href", "/settings");
  });
});

import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalGateConfig } from "../approval-gate-config";

const { listApprovalGates, upsertApprovalGate } = vi.hoisted(() => ({
  listApprovalGates: vi.fn(),
  upsertApprovalGate: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listApprovalGates,
  upsertApprovalGate,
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

const GATES = [
  {
    id: "gate-1",
    branch: "main",
    enabled: true,
    require_sign_off: true,
    updated_by: "admin@forge.test",
    created_at: "2026-07-20T14:28:34Z",
    updated_at: "2026-07-20T14:28:47Z",
  },
  {
    id: "gate-2",
    branch: "test-branch",
    enabled: true,
    require_sign_off: true,
    updated_by: "admin@forge.test",
    created_at: "2026-07-20T22:56:23Z",
    updated_at: "2026-07-20T22:56:23Z",
  },
];

describe("ApprovalGateConfig (VAL-GOV-008 part 3, VAL-GOV-007)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listApprovalGates.mockResolvedValue(GATES);
    upsertApprovalGate.mockImplementation((branch: string, p: { enabled: boolean; require_sign_off: boolean; updated_by: string }) =>
      Promise.resolve({
        id: "gate-new",
        branch,
        enabled: p.enabled,
        require_sign_off: p.require_sign_off,
        updated_by: p.updated_by,
        created_at: "2026-07-20T23:00:00Z",
        updated_at: "2026-07-20T23:00:00Z",
      }),
    );
  });

  it("renders the approval gates heading and lists existing gates by branch", async () => {
    render(withProviders(<ApprovalGateConfig />));
    expect(screen.getByText("Approval Gates")).toBeInTheDocument();
    // "main" appears in the branch label span and in the description
    // paragraph's inline {gate.branch} span — assert at least one match.
    const mainMatches = await screen.findAllByText(/^main$/);
    expect(mainMatches.length).toBeGreaterThanOrEqual(1);
    const testBranchMatches = screen.getAllByText(/^test-branch$/);
    expect(testBranchMatches.length).toBeGreaterThanOrEqual(1);
  });

  it("shows enabled and sign-off-required badges for an enabled gate", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    const enabledBadges = screen.getAllByText("enabled");
    expect(enabledBadges.length).toBe(2);
    const signoffLabels = screen.getAllByText("sign-off required");
    expect(signoffLabels.length).toBe(2);
  });

  it("exposes Enabled and Require human sign-off toggles per gate", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    const enabledToggles = screen.getAllByLabelText("Enabled");
    const signoffToggles = screen.getAllByLabelText("Require human sign-off");
    expect(enabledToggles.length).toBe(2);
    expect(signoffToggles.length).toBe(2);
    expect(enabledToggles[0]).toBeChecked();
  });

  it("enables the Save button only after a toggle changes", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    const saveButtons = screen.getAllByRole("button", { name: /^Save$/ });
    expect(saveButtons[0]).toBeDisabled();
    fireEvent.click(screen.getAllByLabelText("Enabled")[0]);
    expect(saveButtons[0]).not.toBeDisabled();
  });

  it("calls upsertApprovalGate with the new config when Save is clicked", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    fireEvent.click(screen.getAllByLabelText("Enabled")[0]);
    const saveButtons = screen.getAllByRole("button", { name: /^Save$/ });
    fireEvent.click(saveButtons[0]);
    await waitFor(() => expect(upsertApprovalGate).toHaveBeenCalled());
    const call = upsertApprovalGate.mock.calls[0];
    expect(call[0]).toBe("main");
    expect(call[1].enabled).toBe(false);
    expect(call[1].require_sign_off).toBe(true);
  });

  it("create-gate form calls upsertApprovalGate for a new branch", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    fireEvent.change(
      screen.getByLabelText("Branch name for new gate"),
      { target: { value: "release/*" } },
    );
    const createBtn = screen.getByRole("button", {
      name: /Create gate/i,
    });
    fireEvent.click(createBtn);
    await waitFor(() => expect(upsertApprovalGate).toHaveBeenCalled());
    const call = upsertApprovalGate.mock.calls[0];
    expect(call[0]).toBe("release/*");
    expect(call[1].enabled).toBe(true);
    expect(call[1].require_sign_off).toBe(true);
  });

  it("warns when the new-branch name matches an existing gate", async () => {
    render(withProviders(<ApprovalGateConfig />));
    await screen.findAllByText(/^main$/);
    fireEvent.change(
      screen.getByLabelText("Branch name for new gate"),
      { target: { value: "main" } },
    );
    expect(
      await screen.findByText(/A gate for main already exists/i),
    ).toBeInTheDocument();
  });

  it("shows empty state when no gates are configured", async () => {
    listApprovalGates.mockResolvedValue([]);
    render(withProviders(<ApprovalGateConfig />));
    expect(
      await screen.findByText(/No approval gates configured yet/i),
    ).toBeInTheDocument();
  });
});

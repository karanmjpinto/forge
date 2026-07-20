import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ValidationResultList } from "../validation-result-list";

const {
  listValidationResults,
  getValidationResult,
  listAgentRuns,
  listWorkOrders,
  listFeatureNodes,
} = vi.hoisted(() => ({
  listValidationResults: vi.fn(),
  getValidationResult: vi.fn(),
  listAgentRuns: vi.fn(),
  listWorkOrders: vi.fn(),
  listFeatureNodes: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listValidationResults,
  getValidationResult,
  listAgentRuns,
  listWorkOrders,
  listFeatureNodes,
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

const LIST = [
  {
    id: "vr-1",
    agent_run_id: "run-1",
    status: "fail",
    follow_up_work_order_id: "wo-fu-1",
    created_at: "2026-07-19T18:01:43Z",
  },
  {
    id: "vr-2",
    agent_run_id: "run-2",
    status: "pass",
    follow_up_work_order_id: null,
    created_at: "2026-07-19T17:01:43Z",
  },
  {
    id: "vr-3",
    agent_run_id: "run-3",
    status: "fail",
    follow_up_work_order_id: "wo-fu-3",
    created_at: "2026-07-19T16:01:43Z",
  },
];

const AGENT_RUNS = [
  {
    id: "run-1",
    work_order_id: "wo-1",
    status: "success",
    gitleaks_status: "pass",
    started_at: "2026-07-19T18:00:00Z",
    completed_at: "2026-07-19T18:01:43Z",
  },
  {
    id: "run-2",
    work_order_id: "wo-2",
    status: "success",
    gitleaks_status: "pass",
    started_at: "2026-07-19T17:00:00Z",
    completed_at: "2026-07-19T17:01:43Z",
  },
  {
    id: "run-3",
    work_order_id: "wo-3",
    status: "success",
    gitleaks_status: "pass",
    started_at: "2026-07-19T16:00:00Z",
    completed_at: "2026-07-19T16:01:43Z",
  },
];

const WORK_ORDERS = [
  {
    id: "wo-1",
    feature_node_id: "fn-1",
    title: "Implement login",
    status: "in_progress",
    created_at: "2026-07-19T15:00:00Z",
  },
  {
    id: "wo-2",
    feature_node_id: "fn-2",
    title: "Add audit log",
    status: "done",
    created_at: "2026-07-19T14:00:00Z",
  },
  {
    id: "wo-3",
    feature_node_id: "fn-3",
    title: "Fix security issue",
    status: "pending",
    created_at: "2026-07-19T13:00:00Z",
  },
];

const FEATURE_NODES = [
  {
    id: "fn-1",
    parent_id: null,
    requirement_id: "req-1",
    name: "Auth Service",
    status: "approved",
    created_at: "2026-07-19T12:00:00Z",
  },
  {
    id: "fn-2",
    parent_id: null,
    requirement_id: "req-2",
    name: "Audit Layer",
    status: "approved",
    created_at: "2026-07-19T11:00:00Z",
  },
  {
    id: "fn-3",
    parent_id: null,
    requirement_id: "req-3",
    name: "Security Fix",
    status: "approved",
    created_at: "2026-07-19T10:00:00Z",
  },
];

function makeDetail(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: "vr-x",
    agent_run_id: "run-x",
    test_results: { status: "pass", details: { total: 5, passed: 5, failed: 0 } },
    sast_results: { status: "pass", details: { findings: [], total_findings: 0 } },
    qa_findings: { status: "pass", details: { scenarios: [], total: 0, passed: 0, failed: 0 } },
    status: "pass",
    follow_up_work_order_id: null,
    created_at: "2026-07-19T18:01:43Z",
    ...overrides,
  };
}

describe("ValidationResultList (VAL-VALIDATE-022)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listAgentRuns.mockResolvedValue(AGENT_RUNS);
    listWorkOrders.mockResolvedValue(WORK_ORDERS);
    listFeatureNodes.mockResolvedValue(FEATURE_NODES);
    // Default detail hydration: return a pass-style detail keyed by id
    getValidationResult.mockImplementation((id: string) =>
      Promise.resolve(makeDetail({ id })),
    );
  });

  it("renders the aggregate summary (total / passed / failed / pass rate)", async () => {
    listValidationResults.mockResolvedValue(LIST);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("3 Validation Results")).toBeInTheDocument();
    });
    expect(screen.getAllByText("3")[0]).toBeInTheDocument(); // Total tile
    expect(screen.getByText("1")).toBeInTheDocument(); // Passed = 1
  });

  it("renders a row per validation result linking to the detail page", async () => {
    listValidationResults.mockResolvedValue(LIST);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("3 Validation Results")).toBeInTheDocument();
    });
    // Two rows have status=fail → two "Validation Failed" badges (each
    // wrapped in a link to /validation/{id})
    const failLinks = screen.getAllByRole("link", {
      name: /Validation Failed/i,
    });
    expect(failLinks.length).toBe(2);
    // One row has status=pass
    expect(
      screen.getByRole("link", { name: /Validation Passed/i }),
    ).toBeInTheDocument();
    // Agent run links present (font-mono, partial id)
    expect(screen.getByText("run-1")).toBeInTheDocument();
    expect(screen.getByText("run-2")).toBeInTheDocument();
    expect(screen.getByText("run-3")).toBeInTheDocument();
  });

  it("shows the parent Feature Node name as a link", async () => {
    listValidationResults.mockResolvedValue(LIST);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: "Auth Service" }),
    ).toHaveAttribute("href", "/blueprints/fn-1");
  });

  it("filters by status when a filter is selected", async () => {
    listValidationResults.mockResolvedValue(LIST);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("3 Validation Results")).toBeInTheDocument();
    });
    // Initial: unfiltered
    expect(listValidationResults).toHaveBeenCalledWith({});
    // Select "pass"
    const select = screen.getByLabelText("Filter by status");
    fireEvent.change(select, { target: { value: "pass" } });
    await waitFor(() => {
      expect(listValidationResults).toHaveBeenCalledWith({ status: "pass" });
    });
  });

  it("sorts by date — toggling to oldest first", async () => {
    listValidationResults.mockResolvedValue(LIST);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("3 Validation Results")).toBeInTheDocument();
    });
    const select = screen.getByLabelText("Sort by date");
    fireEvent.change(select, { target: { value: "oldest" } });
    // After selecting oldest, the row order should be vr-3, vr-2, vr-1
    // We verify by checking the order of the agent_run_id links rendered
    const runLinks = screen
      .getAllByText(/^run-\d$/)
      .map((el) => el.textContent ?? "");
    expect(runLinks[0]).toBe("run-3");
    expect(runLinks[1]).toBe("run-2");
    expect(runLinks[2]).toBe("run-1");
  });

  it("renders aggregate counts (tests, SAST, QA) per row from the detail endpoint", async () => {
    listValidationResults.mockResolvedValue(LIST);
    getValidationResult.mockImplementation((id: string) => {
      if (id === "vr-1")
        return Promise.resolve(
          makeDetail({
            id,
            status: "fail",
            test_results: { status: "fail", details: { total: 4, passed: 3, failed: 1 } },
            sast_results: {
              status: "fail",
              details: {
                findings: [
                  { severity: "high", file: "a.py", line: 1, rule_id: "B1" },
                ],
                total_findings: 1,
              },
            },
            qa_findings: {
              status: "skipped",
              details: { scenarios: [], total: 0, passed: 0, failed: 0 },
            },
          }),
        );
      if (id === "vr-2")
        return Promise.resolve(
          makeDetail({
            id,
            status: "pass",
            test_results: { status: "pass", details: { total: 5, passed: 5, failed: 0 } },
            sast_results: { status: "pass", details: { findings: [], total_findings: 0 } },
            qa_findings: {
              status: "pass",
              details: { scenarios: [{ scenario: "x", status: "pass" }], total: 1, passed: 1, failed: 0 },
            },
          }),
        );
      if (id === "vr-3")
        return Promise.resolve(
          makeDetail({
            id,
            status: "fail",
            test_results: { status: "fail", details: { total: 6, passed: 4, failed: 2 } },
            sast_results: {
              status: "fail",
              details: {
                findings: [
                  { severity: "low", file: "x.py", line: 1, rule_id: "B2" },
                  { severity: "high", file: "y.py", line: 2, rule_id: "B3" },
                ],
                total_findings: 2,
              },
            },
            qa_findings: {
              status: "fail",
              details: {
                scenarios: [
                  { scenario: "a", status: "pass" },
                  { scenario: "b", status: "fail" },
                ],
                total: 2,
                passed: 1,
                failed: 1,
              },
            },
          }),
        );
      return Promise.resolve(makeDetail({ id }));
    });
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(screen.getByText("3/4")).toBeInTheDocument(); // vr-1 tests
    });
    expect(screen.getByText("5/5")).toBeInTheDocument(); // vr-2 tests
    expect(screen.getByText("1/1")).toBeInTheDocument(); // vr-2 QA
    expect(screen.getByText("4/6")).toBeInTheDocument(); // vr-3 tests
    expect(screen.getByText("1/2")).toBeInTheDocument(); // vr-3 QA
  });

  it("shows an empty state when there are no validation results", async () => {
    listValidationResults.mockResolvedValue([]);
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(
        screen.getByText(/No Validation Results yet/i),
      ).toBeInTheDocument();
    });
  });

  it("shows an error state when the API fails", async () => {
    listValidationResults.mockRejectedValue(new Error("boom"));
    render(withProviders(<ValidationResultList />));
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load validation results/i),
      ).toBeInTheDocument();
    });
  });
});

import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TraceVisualization } from "../trace-visualization";

const { listRequirements, getTraceFromRequirement } = vi.hoisted(() => ({
  listRequirements: vi.fn(),
  getTraceFromRequirement: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listRequirements,
  getTraceFromRequirement,
  ApiClientError: class extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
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

const REQUIREMENTS = [
  {
    id: "req-1",
    title: "M5UT Pass Validation PRD",
    status: "approved",
    author: "test-author-1",
    created_at: "2026-07-20T13:47:10Z",
    updated_at: "2026-07-20T13:47:11Z",
  },
  {
    id: "req-2",
    title: "Audit Transition Test",
    status: "draft",
    author: "test-author-2",
    created_at: "2026-07-20T22:56:23Z",
    updated_at: "2026-07-20T22:56:23Z",
  },
];

const TRACE = {
  requirement: {
    id: "req-1",
    title: "M5UT Pass Validation PRD",
    content: "Test PRD for M5 user testing pass validation",
    status: "approved",
    version: 2,
    author: "test-author-1",
    created_at: "2026-07-20T13:47:10Z",
    updated_at: "2026-07-20T13:47:11Z",
  },
  feature_nodes: [
    {
      id: "fn-1",
      requirement_id: "req-1",
      parent_id: null,
      name: "M5UT Multiply Feature",
      description: "Add multiply function to calculator",
      status: "approved",
      approved_by: "test-approver-1",
      approved_at: "2026-07-20T13:47:36Z",
      created_at: "2026-07-20T13:47:36Z",
    },
  ],
  work_orders: [
    {
      id: "wo-1",
      feature_node_id: "fn-1",
      title: "M5UT Implement Multiply",
      status: "approved",
      created_at: "2026-07-20T13:47:36Z",
    },
  ],
  agent_runs: [
    {
      id: "ar-1",
      work_order_id: "wo-1",
      status: "success",
      gitleaks_status: "pass",
      cost: 0.005,
      duration_seconds: 60,
      temporal_workflow_id: null,
      diff: "--- a/calculator.py\n+++ b/calculator.py\n",
      commit_hash: null,
      merged_at: null,
      merged_by: null,
      started_at: "2026-07-20T13:46:36Z",
      completed_at: "2026-07-20T13:47:36Z",
    },
  ],
  validation_results: [
    {
      id: "vr-1",
      agent_run_id: "ar-1",
      status: "pass",
      follow_up_work_order_id: null,
      test_results: null,
      sast_results: null,
      qa_findings: null,
      created_at: "2026-07-20T13:49:50Z",
    },
  ],
  audit_events: [],
  commit_hash: null,
  agent_run_id: null,
  requirement_id: "req-1",
};

describe("TraceVisualization (VAL-GOV-011)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listRequirements.mockResolvedValue({ items: REQUIREMENTS, total: 2 });
  });

  it("renders a prompt to select a requirement when none is selected", async () => {
    render(withProviders(<TraceVisualization />));
    expect(
      await screen.findByText(/Select a requirement above to render its trace graph/i),
    ).toBeInTheDocument();
  });

  it("renders the trace tree with all five lineage layers", async () => {
    getTraceFromRequirement.mockResolvedValue(TRACE);
    render(withProviders(<TraceVisualization />));
    // Wait for the requirements to load and populate the select options.
    await screen.findByRole("option", { name: /M5UT Pass Validation PRD/i });
    fireEvent.change(screen.getByLabelText(/Select a requirement to trace/i), {
      target: { value: "req-1" },
    });
    await waitFor(() =>
      expect(getTraceFromRequirement).toHaveBeenCalledWith("req-1"),
    );
    // Wait for the trace tree to finish rendering (query resolves).
    expect(await screen.findByText("M5UT Multiply Feature")).toBeInTheDocument();
    expect(screen.getByText("Work Order")).toBeInTheDocument();
    expect(screen.getByText("Agent Run")).toBeInTheDocument();
    expect(screen.getByText("Validation Result")).toBeInTheDocument();
    expect(
      screen.getByText("M5UT Pass Validation PRD"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("M5UT Implement Multiply"),
    ).toBeInTheDocument();
  });

  it("shows empty state when the requirement has no downstream entities", async () => {
    getTraceFromRequirement.mockResolvedValue({
      ...TRACE,
      feature_nodes: [],
      work_orders: [],
      agent_runs: [],
      validation_results: [],
    });
    render(withProviders(<TraceVisualization />));
    await screen.findByRole("option", { name: /Audit Transition Test/i });
    fireEvent.change(screen.getByLabelText(/Select a requirement to trace/i), {
      target: { value: "req-2" },
    });
    expect(
      await screen.findByText(/No downstream Feature Nodes/i),
    ).toBeInTheDocument();
  });
});

import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ValidationResultDetail } from "../validation-result-detail";

const {
  getValidationResult,
  getAgentRun,
  getWorkOrder,
  listFeatureNodes,
} = vi.hoisted(() => ({
  getValidationResult: vi.fn(),
  getAgentRun: vi.fn(),
  getWorkOrder: vi.fn(),
  listFeatureNodes: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  getValidationResult,
  getAgentRun,
  getWorkOrder,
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

const VR = {
  id: "vr-1",
  agent_run_id: "run-1",
  test_results: {
    status: "fail",
    details: { total: 3, passed: 2, failed: 1, failures: [] },
  },
  sast_results: {
    status: "fail",
    details: {
      findings: [
        {
          scanner: "bandit",
          source: "bandit",
          rule_id: "B602",
          cwe: "78",
          severity: "high",
          file: "app.py",
          line: 42,
          message: "shell=True",
        },
      ],
      total_findings: 1,
      bandit_findings_count: 1,
      eslint_security_findings_count: 0,
      reviewer_approved: true,
      sast_authoritative: true,
    },
  },
  qa_findings: {
    status: "pass",
    details: { scenarios: [], total: 0, passed: 0, failed: 0 },
  },
  status: "fail",
  follow_up_work_order_id: "wo-followup-1",
  created_at: "2026-07-19T18:01:43Z",
};

const AGENT_RUN = {
  id: "run-1",
  work_order_id: "wo-1",
  orchestrator_model: "qwen2.5:32b",
  worker_model: "qwen2.5-coder",
  reviewer_model: "deepseek-r1",
  diff: "diff --git a/app.py b/app.py\n",
  status: "success",
  cost: "0.0123",
  duration_seconds: 120,
  temporal_workflow_id: "wf-1",
  gitleaks_status: "pass",
  started_at: "2026-07-19T18:00:00Z",
  completed_at: "2026-07-19T18:01:43Z",
};

const WORK_ORDER = {
  id: "wo-1",
  feature_node_id: "fn-1",
  title: "Implement login endpoint",
  implementation_plan: "plan",
  acceptance_criteria: ["criterion 1"],
  files_to_touch: ["app.py"],
  status: "in_progress",
  assigned_agent_run_id: "run-1",
  created_at: "2026-07-19T17:00:00Z",
};

const FEATURE_NODES = [
  {
    id: "fn-1",
    parent_id: null,
    requirement_id: "req-1",
    name: "Auth Service",
    status: "approved",
    created_at: "2026-07-19T16:00:00Z",
  },
];

describe("ValidationResultDetail (VAL-VALIDATE-013/014)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getAgentRun.mockResolvedValue(AGENT_RUN);
    getWorkOrder.mockResolvedValue(WORK_ORDER);
    listFeatureNodes.mockResolvedValue(FEATURE_NODES);
  });

  it("renders the overall pass/fail status badge prominently", async () => {
    getValidationResult.mockResolvedValue(VR);
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(
        screen.getByRole("status", { name: /Validation Failed/i }),
      ).toBeInTheDocument();
    });
  });

  it("renders all three sections: Tests, SAST findings, QA findings", async () => {
    getValidationResult.mockResolvedValue(VR);
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(screen.getByText("Tests")).toBeInTheDocument();
    });
    expect(screen.getByText("SAST findings")).toBeInTheDocument();
    expect(screen.getByText(/QA findings/i)).toBeInTheDocument();
  });

  it("renders traceability links to agent run, work order, and feature node", async () => {
    getValidationResult.mockResolvedValue(VR);
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Auth Service/i }),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Implement login endpoint/i }),
    ).toBeInTheDocument();
    // Agent run link (font-mono, partial id)
    expect(
      screen.getByRole("link", { name: /Run run-1/ }),
    ).toHaveAttribute("href", "/agents/run-1");
  });

  it("renders the follow-up Work Order link when present", async () => {
    getValidationResult.mockResolvedValue(VR);
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /WO wo-follo/ }),
      ).toBeInTheDocument();
    });
  });

  it("renders 'None (all checks passed)' when there is no follow-up WO", async () => {
    getValidationResult.mockResolvedValue({ ...VR, follow_up_work_order_id: null, status: "pass" });
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(
        screen.getByText(/None \(all checks passed\)/i),
      ).toBeInTheDocument();
    });
  });

  it("renders SAST findings with severity-coded badges (VAL-VALIDATE-023)", async () => {
    getValidationResult.mockResolvedValue(VR);
    render(withProviders(<ValidationResultDetail id="vr-1" />));
    await waitFor(() => {
      expect(screen.getByText("high")).toBeInTheDocument();
    });
    expect(screen.getByText("CWE-78")).toBeInTheDocument();
    expect(screen.getByText("app.py:42")).toBeInTheDocument();
  });

  it("shows an error state when the validation result cannot be loaded", async () => {
    getValidationResult.mockRejectedValue(new Error("boom"));
    render(withProviders(<ValidationResultDetail id="missing" />));
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load validation result/i),
      ).toBeInTheDocument();
    });
  });
});

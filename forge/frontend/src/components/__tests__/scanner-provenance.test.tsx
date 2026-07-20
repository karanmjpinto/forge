import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ScannerProvenance } from "../scanner-provenance";

const { listValidationResults, getValidationResult } = vi.hoisted(() => ({
  listValidationResults: vi.fn(),
  getValidationResult: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listValidationResults,
  getValidationResult,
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
    agent_run_id: "ar-1",
    status: "fail",
    follow_up_work_order_id: "wo-fu-1",
    created_at: "2026-07-19T18:01:43Z",
  },
  {
    id: "vr-2",
    agent_run_id: "ar-2",
    status: "pass",
    follow_up_work_order_id: null,
    created_at: "2026-07-19T17:01:43Z",
  },
];

const DETAIL_FAIL = {
  id: "vr-1",
  agent_run_id: "ar-1",
  status: "fail",
  follow_up_work_order_id: "wo-fu-1",
  test_results: null,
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
          message: "subprocess call with shell=True",
        },
        {
          scanner: "eslint-security",
          source: "eslint-security",
          rule_id: "no-eval",
          severity: "medium",
          file: "src/index.ts",
          line: 10,
          message: "eval can be harmful",
        },
      ],
      llm_reviewer_findings: [
        {
          scanner: "llm-reviewer:deepseek-r1",
          source: "llm-reviewer:deepseek-r1",
          severity: "low",
          file: "app.py",
          line: 50,
          message: "Possible issue noted by reviewer",
        },
      ],
      total_findings: 2,
      bandit_findings_count: 1,
      eslint_security_findings_count: 1,
      reviewer_approved: true,
      sast_authoritative: true,
    },
  },
  qa_findings: {
    status: "pass",
    details: {
      scenarios: [
        {
          scenario: "Login flow",
          status: "pass",
          source: "playwright",
        },
      ],
    },
  },
  created_at: "2026-07-19T18:01:43Z",
};

const DETAIL_PASS = {
  id: "vr-2",
  agent_run_id: "ar-2",
  status: "pass",
  follow_up_work_order_id: null,
  test_results: null,
  sast_results: { status: "pass", details: { findings: [] } },
  qa_findings: null,
  created_at: "2026-07-19T17:01:43Z",
};

describe("ScannerProvenance (VAL-GOV-012)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listValidationResults.mockResolvedValue(LIST);
    getValidationResult.mockImplementation((id: string) => {
      if (id === "vr-1") return Promise.resolve(DETAIL_FAIL);
      return Promise.resolve(DETAIL_PASS);
    });
  });

  it("renders the scanner provenance section with authoritative/non-authoritative buckets", async () => {
    render(withProviders(<ScannerProvenance />));
    expect(screen.getByText("Scanner Provenance")).toBeInTheDocument();
    await waitFor(() => expect(listValidationResults).toHaveBeenCalled());
  });

  it("bucketizes findings by scanner source — bandit, eslint-security, playwright, llm-reviewer", async () => {
    render(withProviders(<ScannerProvenance />));
    await screen.findByText("Bandit (Python SAST)");
    expect(screen.getByText("ESLint security (TS SAST)")).toBeInTheDocument();
    expect(screen.getByText("Playwright QA")).toBeInTheDocument();
    expect(
      screen.getByText("LLM reviewer (deepseek-r1)"),
    ).toBeInTheDocument();
    // Wait for the per-result breakdown to render (details query resolved)
    // then check the count "1" appears at least 4 times (bandit, eslint,
    // playwright, llm-reviewer each have 1 finding).
    await screen.findByRole("link", { name: "vr-1" });
    const ones = screen.getAllByText(/^1$/);
    expect(ones.length).toBeGreaterThanOrEqual(4);
  });

  it("labels deterministic scanners as authoritative and LLM as non-authoritative", async () => {
    render(withProviders(<ScannerProvenance />));
    await screen.findByText("Bandit (Python SAST)");
    // Three authoritative badges for bandit/eslint/playwright
    const authoritative = screen.getAllByLabelText("Authoritative");
    expect(authoritative.length).toBe(3);
    const nonAuth = screen.getAllByLabelText("Non-authoritative");
    expect(nonAuth.length).toBeGreaterThanOrEqual(1);
  });

  it("renders a per-result breakdown row with links to /validation/{id}", async () => {
    render(withProviders(<ScannerProvenance />));
    await screen.findByText("Per-result breakdown");
    const link = await screen.findByRole("link", { name: "vr-1" });
    expect(link).toHaveAttribute("href", "/validation/vr-1");
  });

  it("shows empty state when there are no validation results", async () => {
    listValidationResults.mockResolvedValue([]);
    render(withProviders(<ScannerProvenance />));
    await waitFor(() =>
      expect(
        screen.getByText(/No validation results yet/i),
      ).toBeInTheDocument(),
    );
  });
});

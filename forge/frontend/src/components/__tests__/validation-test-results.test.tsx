import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { ValidationTestResults } from "../validation-test-results";

describe("ValidationTestResults (VAL-VALIDATE-013)", () => {
  it("renders the test totals from the full PhaseResult shape", () => {
    render(
      <ValidationTestResults
        testResults={{
          status: "fail",
          started_at: "2026-07-19T18:01:43Z",
          completed_at: "2026-07-19T18:01:45Z",
          duration_seconds: 2.1,
          details: {
            total: 5,
            passed: 3,
            failed: 2,
            failures: [
              {
                name: "test_login_rejects_bad_password",
                error: "AssertionError: expected 401, got 200",
                stack_trace: "  at line 42 in test_auth.py",
              },
            ],
          },
          error: null,
        }}
      />,
    );
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("2.10s")).toBeInTheDocument();
    expect(
      screen.getByText("test_login_rejects_bad_password"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("AssertionError: expected 401, got 200"),
    ).toBeInTheDocument();
  });

  it("renders the minimal older shape (status + error only)", () => {
    render(
      <ValidationTestResults
        testResults={{
          status: "error",
          error: "Diff check failed: error: corrupt patch at line 6\n",
        }}
      />,
    );
    // Error message is surfaced
    expect(
      screen.getByText(/corrupt patch at line 6/),
    ).toBeInTheDocument();
    // Phase status badge renders "error"
    expect(screen.getByLabelText("Phase error")).toBeInTheDocument();
  });

  it("renders lint findings stored under details.findings", () => {
    render(
      <ValidationTestResults
        testResults={{
          status: "fail",
          details: {
            total: 2,
            passed: 2,
            failed: 0,
            findings: [
              {
                rule_id: "F841",
                severity: "warning",
                file: "src/app.py",
                line: 12,
                message: "local variable unused",
              },
            ],
          },
        }}
      />,
    );
    expect(screen.getByText("F841")).toBeInTheDocument();
    expect(screen.getByText(/local variable unused/)).toBeInTheDocument();
    expect(screen.getByText("src/app.py:12")).toBeInTheDocument();
  });

  it("shows a skipped message when the phase was skipped", () => {
    render(
      <ValidationTestResults
        testResults={{ status: "skipped", findings: [] }}
      />,
    );
    expect(
      screen.getByText(/Tests were skipped/i),
    ).toBeInTheDocument();
  });

  it("handles null test_results gracefully", () => {
    render(<ValidationTestResults testResults={null} />);
    expect(
      screen.getByText(/No test results recorded/i),
    ).toBeInTheDocument();
  });
});

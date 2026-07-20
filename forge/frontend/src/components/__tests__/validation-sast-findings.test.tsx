import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ValidationSastFindings } from "../validation-sast-findings";

describe("ValidationSastFindings (VAL-VALIDATE-013, VAL-VALIDATE-023)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders severity-coded badges with distinct colours per severity", () => {
    render(
      <ValidationSastFindings
        sastResults={{
          status: "fail",
          details: {
            findings: [
              {
                scanner: "bandit",
                source: "bandit",
                rule_id: "B602",
                cwe: "78",
                severity: "high",
                confidence: "high",
                file: "app.py",
                line: 42,
                message: "subprocess call with shell=True",
              },
              {
                scanner: "eslint-security",
                source: "eslint-security",
                rule_id: "no-eval",
                cwe: null,
                severity: "medium",
                confidence: "high",
                file: "src/index.ts",
                line: 10,
                message: "eval can be harmful",
              },
              {
                scanner: "bandit",
                source: "bandit",
                rule_id: "B101",
                cwe: null,
                severity: "low",
                confidence: "low",
                file: "util.py",
                line: 5,
                message: "assert used",
              },
            ],
            total_findings: 3,
            bandit_findings_count: 2,
            eslint_security_findings_count: 1,
            scanned_files: ["app.py", "src/index.ts", "util.py"],
            reviewer_approved: true,
            sast_authoritative: true,
          },
        }}
      />,
    );
    // Each severity rendered
    expect(screen.getByText("high")).toBeInTheDocument();
    expect(screen.getByText("medium")).toBeInTheDocument();
    expect(screen.getByText("low")).toBeInTheDocument();
    // CWE badge
    expect(screen.getByText("CWE-78")).toBeInTheDocument();
    // Scanner provenance
    expect(screen.getAllByText("bandit").length).toBeGreaterThan(0);
    expect(screen.getAllByText("eslint-security").length).toBeGreaterThan(0);
    // File:line
    expect(screen.getByText("app.py:42")).toBeInTheDocument();
    // Reviewer approved provenance note
    expect(
      screen.getByText(/reviewer approved — SAST is authoritative/i),
    ).toBeInTheDocument();
  });

  it("sorts findings by severity (default: descending)", () => {
    render(
      <ValidationSastFindings
        sastResults={{
          status: "fail",
          details: {
            findings: [
              {
                rule_id: "low-rule",
                severity: "low",
                file: "a.py",
                line: 1,
                message: "low severity",
              },
              {
                rule_id: "high-rule",
                severity: "high",
                file: "b.py",
                line: 2,
                message: "high severity",
              },
              {
                rule_id: "med-rule",
                severity: "medium",
                file: "c.py",
                line: 3,
                message: "medium severity",
              },
            ],
            total_findings: 3,
          },
        }}
      />,
    );
    // Default sort: descending severity → high, medium, low
    const ruleIds = screen
      .getAllByText(/-rule$/)
      .map((el) => el.textContent ?? "");
    expect(ruleIds[0]).toBe("high-rule");
    expect(ruleIds[1]).toBe("med-rule");
    expect(ruleIds[2]).toBe("low-rule");
  });

  it("allows the user to change sort key and order", () => {
    render(
      <ValidationSastFindings
        sastResults={{
          status: "fail",
          details: {
            findings: [
              {
                rule_id: "z-rule",
                severity: "high",
                file: "b.py",
                line: 2,
                message: "z",
              },
              {
                rule_id: "a-rule",
                severity: "low",
                file: "a.py",
                line: 1,
                message: "a",
              },
            ],
            total_findings: 2,
          },
        }}
      />,
    );
    const select = screen.getByLabelText("Sort SAST findings by");
    // Change to sort by file
    fireEvent.change(select, { target: { value: "file" } });
    // Toggle to ascending — the button starts as "Sort descending"
    const toggle = screen.getByLabelText(/Sort descending/i);
    fireEvent.click(toggle);
    // Now sorted by file ascending: a.py before b.py
    const ruleIds = screen
      .getAllByText(/-rule$/)
      .map((el) => el.textContent ?? "");
    expect(ruleIds[0]).toBe("a-rule");
    expect(ruleIds[1]).toBe("z-rule");
  });

  it("renders the minimal older shape ({status, findings: []})", () => {
    render(
      <ValidationSastFindings
        sastResults={{ status: "skipped", findings: [] }}
      />,
    );
    expect(screen.getByLabelText("Phase skipped")).toBeInTheDocument();
    expect(
      screen.getByText(/SAST was skipped/i),
    ).toBeInTheDocument();
  });

  it("shows LLM reviewer findings in a non-authoritative subsection", () => {
    render(
      <ValidationSastFindings
        sastResults={{
          status: "fail",
          details: {
            findings: [
              {
                scanner: "bandit",
                source: "bandit",
                rule_id: "B602",
                severity: "high",
                file: "app.py",
                line: 42,
                message: "shell=True",
              },
            ],
            llm_reviewer_findings: [
              {
                scanner: "llm-reviewer",
                source: "llm-reviewer:deepseek-r1",
                rule_id: "llm-1",
                severity: "low",
                file: "app.py",
                line: 50,
                message: "minor concern",
              },
            ],
            total_findings: 1,
            reviewer_approved: true,
            sast_authoritative: true,
          },
        }}
      />,
    );
    expect(
      screen.getByText(/LLM reviewer findings/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/non-authoritative, provenance only/i),
    ).toBeInTheDocument();
    expect(screen.getByText("llm-reviewer:deepseek-r1")).toBeInTheDocument();
  });

  it("renders a clean pass message when there are no findings", () => {
    render(
      <ValidationSastFindings
        sastResults={{
          status: "pass",
          details: { findings: [], total_findings: 0 },
        }}
      />,
    );
    expect(
      screen.getByText(/No SAST findings/i),
    ).toBeInTheDocument();
  });

  it("handles null sast_results gracefully", () => {
    render(<ValidationSastFindings sastResults={null} />);
    expect(
      screen.getByText(/No SAST results recorded/i),
    ).toBeInTheDocument();
  });
});

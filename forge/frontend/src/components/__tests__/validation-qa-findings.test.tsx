import { describe, expect, it } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ValidationQaFindings } from "../validation-qa-findings";

describe("ValidationQaFindings (VAL-VALIDATE-013, VAL-VALIDATE-024)", () => {
  it("renders scenario totals and per-scenario pass/fail status", () => {
    render(
      <ValidationQaFindings
        qaFindings={{
          status: "fail",
          started_at: "2026-07-19T18:01:43Z",
          completed_at: "2026-07-19T18:01:50Z",
          duration_seconds: 7.0,
          details: {
            scenarios: [
              {
                scenario: "page_renders_content",
                status: "pass",
                steps: [{ action: "navigate", target: "http://app", result: "loaded" }],
                error: null,
              },
              {
                scenario: "interactive_elements_present",
                status: "fail",
                steps: [
                  { action: "query", selector: "button, a[href]", count: 0 },
                ],
                error: "No interactive elements found",
              },
            ],
            total: 2,
            passed: 1,
            failed: 1,
          },
        }}
      />,
    );
    expect(screen.getByText("2")).toBeInTheDocument(); // total
    // "1" appears in both Passed and Failed tiles — assert via getAllByText
    expect(screen.getAllByText("1").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("page_renders_content")).toBeInTheDocument();
    expect(screen.getByText("interactive_elements_present")).toBeInTheDocument();
    expect(
      screen.getByText("No interactive elements found"),
    ).toBeInTheDocument();
  });

  it("renders a failure screenshot as an inline image when present (VAL-VALIDATE-024)", () => {
    render(
      <ValidationQaFindings
        qaFindings={{
          status: "fail",
          details: {
            scenarios: [
              {
                scenario: "page_renders_content",
                status: "fail",
                steps: [],
                error: "Page rendered empty body",
                screenshot: "data:image/png;base64,iVBORw0KGgo=",
              },
            ],
            total: 1,
            passed: 0,
            failed: 1,
          },
        }}
      />,
    );
    // Screenshot is hidden by default, "View screenshot" button shown
    const viewBtn = screen.getByRole("button", { name: /View screenshot/i });
    expect(viewBtn).toBeInTheDocument();
    // Click to reveal
    fireEvent.click(viewBtn);
    const img = screen.getByAltText(
      "Failure screenshot for scenario page_renders_content",
    ) as HTMLImageElement;
    expect(img.tagName).toBe("IMG");
    expect(img.src).toContain("data:image/png;base64,");
    // After opening, button label flips
    expect(screen.getByRole("button", { name: /Hide screenshot/i })).toBeInTheDocument();
    // Download link is present
    expect(screen.getByText(/Download screenshot/i)).toBeInTheDocument();
  });

  it("renders multiple failing scenarios each with their own screenshot button", () => {
    render(
      <ValidationQaFindings
        qaFindings={{
          status: "fail",
          details: {
            scenarios: [
              {
                scenario: "scenario_a",
                status: "fail",
                screenshot: "data:image/png;base64,aaa",
              },
              {
                scenario: "scenario_b",
                status: "fail",
                screenshot: "data:image/png;base64,bbb",
              },
            ],
            total: 2,
            passed: 0,
            failed: 2,
          },
        }}
      />,
    );
    expect(
      screen.getAllByRole("button", { name: /View screenshot/i }).length,
    ).toBe(2);
  });

  it("shows a 'no screenshot captured' note for failures without screenshots", () => {
    render(
      <ValidationQaFindings
        qaFindings={{
          status: "fail",
          details: {
            scenarios: [
              { scenario: "no_screenshot_scenario", status: "fail", steps: [], error: "boom" },
            ],
            total: 1,
            passed: 0,
            failed: 1,
          },
        }}
      />,
    );
    expect(
      screen.getByText(/No screenshot captured for this failure/i),
    ).toBeInTheDocument();
  });

  it("shows a graceful 'not applicable' message for non-web-app Work Orders (VAL-VALIDATE-028)", () => {
    render(
      <ValidationQaFindings
        qaFindings={{ status: "skipped" }}
      />,
    );
    expect(
      screen.getByText(/QA was skipped/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/VAL-VALIDATE-028/i)).toBeInTheDocument();
  });

  it("renders the minimal older shape ({status, scenarios: []})", () => {
    render(
      <ValidationQaFindings
        qaFindings={{ status: "skipped", scenarios: [] }}
      />,
    );
    expect(screen.getByLabelText("Phase skipped")).toBeInTheDocument();
  });

  it("handles null qa_findings gracefully", () => {
    render(<ValidationQaFindings qaFindings={null} />);
    expect(
      screen.getByText(/No QA results recorded/i),
    ).toBeInTheDocument();
  });
});

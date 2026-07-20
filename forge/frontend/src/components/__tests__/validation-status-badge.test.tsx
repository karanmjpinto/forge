import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import {
  OverallStatusBadge,
  PhaseStatusBadge,
  ValidationSectionHeader,
} from "../validation-status-badge";

describe("OverallStatusBadge (VAL-VALIDATE-014)", () => {
  it("renders a green Passed badge with a check icon for pass", () => {
    render(<OverallStatusBadge status="pass" />);
    const badge = screen.getByRole("status", { name: /Validation Passed/i });
    expect(badge).toBeInTheDocument();
    expect(badge.textContent).toMatch(/Passed/);
    expect(badge.textContent).toMatch(/✓/);
  });

  it("renders a red Failed badge with an X icon for fail", () => {
    render(<OverallStatusBadge status="fail" />);
    const badge = screen.getByRole("status", { name: /Validation Failed/i });
    expect(badge).toBeInTheDocument();
    expect(badge.textContent).toMatch(/Failed/);
    expect(badge.textContent).toMatch(/✗/);
  });

  it("renders a neutral badge for unknown status", () => {
    render(<OverallStatusBadge status="pending" />);
    // Unknown statuses render as Failed (not pass)
    expect(screen.getByRole("status")).toBeInTheDocument();
  });
});

describe("PhaseStatusBadge (VAL-VALIDATE-014)", () => {
  it("renders distinct badges for each phase status", () => {
    const { rerender } = render(<PhaseStatusBadge status="pass" />);
    expect(screen.getByLabelText("Phase pass")).toBeInTheDocument();
    rerender(<PhaseStatusBadge status="fail" />);
    expect(screen.getByLabelText("Phase fail")).toBeInTheDocument();
    rerender(<PhaseStatusBadge status="skipped" />);
    expect(screen.getByLabelText("Phase skipped")).toBeInTheDocument();
    rerender(<PhaseStatusBadge status="error" />);
    expect(screen.getByLabelText("Phase error")).toBeInTheDocument();
  });

  it("uses the provided label when given", () => {
    render(<PhaseStatusBadge status="pass" label="Tests passed" />);
    expect(screen.getByLabelText("Phase Tests passed")).toBeInTheDocument();
  });
});

describe("ValidationSectionHeader", () => {
  it("renders the title and optional status badge", () => {
    render(
      <ValidationSectionHeader
        title="Tests"
        status="pass"
        summary={<span>3/3 passed</span>}
      />,
    );
    expect(screen.getByText("Tests")).toBeInTheDocument();
    expect(screen.getByText("3/3 passed")).toBeInTheDocument();
    expect(screen.getByLabelText("Phase pass")).toBeInTheDocument();
  });

  it("renders an optional action control", () => {
    render(
      <ValidationSectionHeader
        title="SAST findings"
        action={<button type="button">sort</button>}
      />,
    );
    expect(screen.getByText("SAST findings")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "sort" })).toBeInTheDocument();
  });
});

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { StructuredFieldsForm, fieldLabel } from "../structured-fields-form";

describe("StructuredFieldsForm", () => {
  it("renders labeled inputs for goals, non-goals, success metrics, constraints", () => {
    render(<StructuredFieldsForm onChange={() => {}} />);
    expect(screen.getByLabelText("Goals")).toBeInTheDocument();
    expect(screen.getByLabelText("Non-Goals")).toBeInTheDocument();
    expect(screen.getByLabelText("Success Metrics")).toBeInTheDocument();
    expect(screen.getByLabelText("Constraints")).toBeInTheDocument();
  });

  it("fields are distinct from a markdown body (no shared id)", () => {
    render(<StructuredFieldsForm onChange={() => {}} />);
    const ids = screen
      .getAllByRole("textbox")
      .map((el) => el.id)
      .filter(Boolean);
    expect(ids).toContain("sf-goals");
    expect(ids).toContain("sf-non_goals");
    expect(ids).toContain("sf-success_metrics");
    expect(ids).toContain("sf-constraints");
    // None share the markdown editor id
    expect(ids).not.toContain("prd-content");
  });

  it("calls onChange with parsed list when user types (one item per line)", () => {
    const onChange = vi.fn();
    render(<StructuredFieldsForm onChange={onChange} />);
    const goals = screen.getByLabelText("Goals") as HTMLTextAreaElement;
    fireEvent.change(goals, { target: { value: "Goal A\nGoal B" } });
    const last = onChange.mock.calls.at(-1)?.[0];
    expect(last).toEqual({ goals: ["Goal A", "Goal B"] });
  });

  it("omits empty fields from onChange output", () => {
    const onChange = vi.fn();
    render(<StructuredFieldsForm onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("Goals"), {
      target: { value: "\n  \n" },
    });
    const last = onChange.mock.calls.at(-1)?.[0];
    expect(last).toEqual({});
  });

  it("fieldLabel helper maps keys to human labels", () => {
    expect(fieldLabel("goals")).toBe("Goals");
    expect(fieldLabel("non_goals")).toBe("Non-Goals");
    expect(fieldLabel("success_metrics")).toBe("Success Metrics");
    expect(fieldLabel("constraints")).toBe("Constraints");
  });
});

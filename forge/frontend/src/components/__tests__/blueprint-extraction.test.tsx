import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BlueprintExtraction } from "../blueprint-extraction";

const {
  listRequirements,
  extractFeatureNodes,
  approveFeatureNodes,
  rejectFeatureNodes,
} = vi.hoisted(() => ({
  listRequirements: vi.fn(),
  extractFeatureNodes: vi.fn(),
  approveFeatureNodes: vi.fn(),
  rejectFeatureNodes: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listRequirements,
  extractFeatureNodes,
  approveFeatureNodes,
  rejectFeatureNodes,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

describe("BlueprintExtraction", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listRequirements.mockResolvedValue({
      items: [
        {
          id: "req-1",
          title: "Auth Service",
          status: "approved",
          author: "pm@x.com",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
      ],
      total: 1,
    });
  });

  it("renders PRD selector, approver input, and extract button", async () => {
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      // Option text is "Auth Service (approved)".
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /Extract Feature Nodes/i }),
    ).toBeDisabled();
  });

  it("selecting a PRD enables extraction and triggers the API", async () => {
    extractFeatureNodes.mockResolvedValue({
      thread_id: "t1",
      status: "proposed",
      proposed_tree: [
        {
          temp_id: "tmp-1",
          parent_temp_id: null,
          name: "Auth Module",
          description: "Top-level auth",
          architectural_notes: "JWT",
          dependencies: [],
        },
      ],
      extraction_meta: {},
      error: null,
    });
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    // Select the PRD
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "req-1" },
    });
    const extractBtn = screen.getByRole("button", {
      name: /Extract Feature Nodes/i,
    });
    expect(extractBtn).not.toBeDisabled();
    fireEvent.click(extractBtn);
    await waitFor(() => {
      expect(extractFeatureNodes).toHaveBeenCalledWith({
        requirement_id: "req-1",
      });
    });
  });

  it("shows the proposed tree with approve/reject buttons after extraction", async () => {
    extractFeatureNodes.mockResolvedValue({
      thread_id: "t1",
      status: "proposed",
      proposed_tree: [
        {
          temp_id: "tmp-1",
          parent_temp_id: null,
          name: "Auth Module",
          description: "Top-level auth",
          architectural_notes: "JWT",
          dependencies: [],
        },
        {
          temp_id: "tmp-2",
          parent_temp_id: "tmp-1",
          name: "Login",
          description: "Login sub",
          architectural_notes: null,
          dependencies: [],
        },
      ],
      extraction_meta: {},
      error: null,
    });
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "req-1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Extract Feature Nodes/i }),
    );
    await waitFor(() => {
      expect(screen.getByText(/Proposed Tree/)).toBeInTheDocument();
    });
    expect(screen.getByText("Auth Module")).toBeInTheDocument();
    expect(screen.getByText("Login")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Approve Tree/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Reject Tree/i }),
    ).toBeInTheDocument();
  });

  it("clicking Approve calls approveFeatureNodes with thread_id and approver", async () => {
    extractFeatureNodes.mockResolvedValue({
      thread_id: "t1",
      status: "proposed",
      proposed_tree: [
        {
          temp_id: "tmp-1",
          parent_temp_id: null,
          name: "Auth Module",
          description: "Top-level auth",
          dependencies: [],
        },
      ],
      extraction_meta: {},
      error: null,
    });
    approveFeatureNodes.mockResolvedValue({
      status: "approved",
      thread_id: "t1",
      committed_node_ids: ["fn-1"],
    });
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "req-1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Extract Feature Nodes/i }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Approve Tree/i }),
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Approve Tree/i }));
    await waitFor(() => {
      expect(approveFeatureNodes).toHaveBeenCalledWith({
        thread_id: "t1",
        approver: "reviewer@forge.local",
      });
    });
    await waitFor(() => {
      expect(screen.getByText(/Approved 1 feature node/i)).toBeInTheDocument();
    });
  });

  it("clicking Reject calls rejectFeatureNodes and shows success message", async () => {
    extractFeatureNodes.mockResolvedValue({
      thread_id: "t1",
      status: "proposed",
      proposed_tree: [
        {
          temp_id: "tmp-1",
          parent_temp_id: null,
          name: "Auth Module",
          description: "Top-level auth",
          dependencies: [],
        },
      ],
      extraction_meta: {},
      error: null,
    });
    rejectFeatureNodes.mockResolvedValue({
      status: "rejected",
      thread_id: "t1",
      rejected_node_ids: [],
    });
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "req-1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Extract Feature Nodes/i }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Reject Tree/i }),
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Reject Tree/i }));
    await waitFor(() => {
      expect(rejectFeatureNodes).toHaveBeenCalledWith({
        thread_id: "t1",
        approver: "reviewer@forge.local",
      });
    });
    await waitFor(() => {
      expect(
        screen.getByText(/Rejected. You can re-run extraction/i),
      ).toBeInTheDocument();
    });
  });

  it("shows error message when extraction fails", async () => {
    extractFeatureNodes.mockRejectedValue(new Error("LLM unavailable"));
    render(withProviders(<BlueprintExtraction />));
    await waitFor(() => {
      expect(screen.getByText(/Auth Service/)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "req-1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Extract Feature Nodes/i }),
    );
    await waitFor(() => {
      expect(screen.getByText(/LLM unavailable/i)).toBeInTheDocument();
    });
  });
});

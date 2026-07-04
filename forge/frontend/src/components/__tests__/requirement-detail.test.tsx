import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RequirementDetail } from "../requirement-detail";

const { getRequirement, archiveRequirement } = vi.hoisted(() => ({
  getRequirement: vi.fn(),
  archiveRequirement: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ getRequirement, archiveRequirement }));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const PRD = {
  id: "r1",
  title: "Auth Service",
  content: "# Auth\n\nSome **bold** text.",
  structured_fields: {
    goals: ["Secure login", "SSO"],
    non_goals: ["OAuth provider"],
    success_metrics: ["<1s login"],
    constraints: ["No external API keys"],
  },
  version: 3,
  status: "draft",
  author: "pm@x.com",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

describe("RequirementDetail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders title, status, author, version, and rendered markdown", async () => {
    getRequirement.mockResolvedValue(PRD);
    render(withProviders(<RequirementDetail id="r1" />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    expect(screen.getByText(/v3/)).toBeInTheDocument();
    expect(screen.getByText(/pm@x.com/)).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
    // Rendered markdown: heading + bold text
    expect(screen.getByText("Auth")).toBeInTheDocument();
    expect(screen.getByText("bold")).toBeInTheDocument();
  });

  it("renders structured field values", async () => {
    getRequirement.mockResolvedValue(PRD);
    render(withProviders(<RequirementDetail id="r1" />));
    await waitFor(() => {
      expect(screen.getByText("Secure login")).toBeInTheDocument();
    });
    expect(screen.getByText("SSO")).toBeInTheDocument();
    expect(screen.getByText("OAuth provider")).toBeInTheDocument();
    expect(screen.getByText("<1s login")).toBeInTheDocument();
    expect(screen.getByText("No external API keys")).toBeInTheDocument();
  });

  it("provides Edit and Archive actions for full lifecycle", async () => {
    getRequirement.mockResolvedValue(PRD);
    render(withProviders(<RequirementDetail id="r1" />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    const editLink = screen.getByRole("link", { name: "Edit" });
    expect(editLink).toHaveAttribute("href", "/requirements/r1/edit");
    expect(screen.getByRole("button", { name: "Archive" })).toBeInTheDocument();
  });

  it("archiving calls archiveRequirement and shows success message", async () => {
    getRequirement.mockResolvedValue(PRD);
    archiveRequirement.mockResolvedValue({
      id: "r1",
      status: "archived",
      archived: true,
    });
    render(withProviders(<RequirementDetail id="r1" />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(archiveRequirement).toHaveBeenCalledWith("r1");
    });
    await waitFor(() => {
      expect(screen.getByText(/PRD archived/i)).toBeInTheDocument();
    });
  });

  it("shows error state when PRD does not exist", async () => {
    getRequirement.mockRejectedValue(new Error("not found"));
    render(withProviders(<RequirementDetail id="missing" />));
    await waitFor(() => {
      expect(screen.getByText(/Failed to load PRD/i)).toBeInTheDocument();
    });
  });
});

import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RequirementList } from "../requirement-list";

const { listRequirements, archiveRequirement } = vi.hoisted(() => ({
  listRequirements: vi.fn(),
  archiveRequirement: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listRequirements,
  archiveRequirement,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

describe("RequirementList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows empty state with Create PRD CTA when no PRDs exist", async () => {
    listRequirements.mockResolvedValue({ items: [], total: 0 });
    render(withProviders(<RequirementList />));
    await waitFor(() => {
      expect(screen.getByText(/No PRDs yet/i)).toBeInTheDocument();
    });
    expect(
      screen.getByRole("link", { name: /Create PRD/i }),
    ).toHaveAttribute("href", "/requirements/new");
  });

  it("renders PRD rows with title, status, author, dates", async () => {
    listRequirements.mockResolvedValue({
      items: [
        {
          id: "u1",
          title: "Auth Service",
          status: "draft",
          author: "pm@x.com",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
        {
          id: "u2",
          title: "Billing",
          status: "approved",
          author: "ceo@x.com",
          created_at: "2026-02-01T00:00:00Z",
          updated_at: "2026-02-03T00:00:00Z",
        },
      ],
      total: 2,
    });
    render(withProviders(<RequirementList />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
      expect(screen.getByText("Billing")).toBeInTheDocument();
    });
    expect(screen.getByText("draft")).toBeInTheDocument();
    expect(screen.getByText("approved")).toBeInTheDocument();
    expect(screen.getByText("pm@x.com")).toBeInTheDocument();
    expect(screen.getByText("ceo@x.com")).toBeInTheDocument();
  });

  it("each list item links to its detail view", async () => {
    listRequirements.mockResolvedValue({
      items: [
        {
          id: "u1",
          title: "Auth Service",
          status: "draft",
          author: "pm@x.com",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
      ],
      total: 1,
    });
    render(withProviders(<RequirementList />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    const link = screen.getByRole("link", { name: "Auth Service" });
    expect(link).toHaveAttribute("href", "/requirements/u1");
  });

  it("archive button calls archiveRequirement", async () => {
    listRequirements.mockResolvedValue({
      items: [
        {
          id: "u1",
          title: "Auth Service",
          status: "draft",
          author: "pm@x.com",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
      ],
      total: 1,
    });
    archiveRequirement.mockResolvedValue({
      id: "u1",
      status: "archived",
      archived: true,
    });
    render(withProviders(<RequirementList />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Archive Auth Service/i }));
    await waitFor(() => {
      expect(archiveRequirement).toHaveBeenCalledWith("u1");
    });
  });
});

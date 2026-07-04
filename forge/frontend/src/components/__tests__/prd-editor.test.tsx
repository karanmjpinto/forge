import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PrdEditor } from "../prd-editor";

// Mock the API client
vi.mock("@/lib/api", () => ({
  createRequirement: vi.fn(async (input: Record<string, unknown>) => ({
    id: "test-uuid-123",
    title: input.title,
    content: input.content,
    structured_fields: input.structured_fields ?? null,
    version: 1,
    status: "draft",
    author: input.author,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  })),
  updateRequirement: vi.fn(),
  getRequirement: vi.fn(),
  ApiClientError: class extends Error {},
}));

const pushMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/requirements/new",
  useSearchParams: () => new URLSearchParams(),
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

describe("PrdEditor (create mode)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders a title field marked required", () => {
    render(withProviders(<PrdEditor mode="create" />));
    const titleInput = screen.getByLabelText(/Title/);
    expect(titleInput).toBeRequired();
    expect(titleInput).toHaveAttribute("aria-required", "true");
  });

  it("renders markdown editor and structured fields (distinct inputs)", () => {
    render(withProviders(<PrdEditor mode="create" />));
    expect(screen.getByLabelText("Markdown content")).toBeInTheDocument();
    expect(screen.getByLabelText("Goals")).toBeInTheDocument();
    expect(screen.getByLabelText("Non-Goals")).toBeInTheDocument();
    expect(screen.getByLabelText("Success Metrics")).toBeInTheDocument();
    expect(screen.getByLabelText("Constraints")).toBeInTheDocument();
  });

  it("shows a Save button", () => {
    render(withProviders(<PrdEditor mode="create" />));
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
  });

  it("shows validation error when saving with empty title", async () => {
    render(withProviders(<PrdEditor mode="create" />));
    // Add content but no title
    fireEvent.change(screen.getByLabelText("Markdown content"), {
      target: { value: "Some content" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      screen.getAllByText(/Title is required/i).length,
    ).toBeGreaterThan(0);
  });

  it("creates a PRD on save and navigates to detail", async () => {
    const { createRequirement } = await import("@/lib/api");
    render(withProviders(<PrdEditor mode="create" />));
    fireEvent.change(screen.getByLabelText(/Title/), {
      target: { value: "Auth Service" },
    });
    fireEvent.change(screen.getByLabelText("Author"), {
      target: { value: "pm@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Markdown content"), {
      target: { value: "# Auth\n\nBackground." },
    });
    fireEvent.change(screen.getByLabelText("Goals"), {
      target: { value: "Secure login" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(createRequirement).toHaveBeenCalledOnce();
    });
    const call = (createRequirement as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(call.title).toBe("Auth Service");
    expect(call.content).toContain("# Auth");
    expect(call.author).toBe("pm@example.com");
    expect(call.structured_fields.goals).toEqual(["Secure login"]);

    await waitFor(() => {
      expect(pushMock).toHaveBeenCalledWith("/requirements/test-uuid-123");
    });
  });
});

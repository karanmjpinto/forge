import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TaskBoard } from "../task-board";
import type { TaskTrackingEntry } from "@/lib/types";

const { listTaskTracking } = vi.hoisted(() => ({
  listTaskTracking: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  listTaskTracking,
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

function makeEntry(
  overrides: Partial<TaskTrackingEntry> & { id: string },
): TaskTrackingEntry {
  return {
    entity_type: "work_order",
    entity_id: "00000000-0000-0000-0000-000000000000",
    title: "Untitled",
    huly_equivalent_field: "task",
    huly_id: null,
    parent_huly_id: null,
    status: "todo",
    assignee: null,
    comments: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

const SAMPLE_ENTRIES: TaskTrackingEntry[] = [
  makeEntry({
    id: "tt-1",
    entity_type: "feature_node",
    entity_id: "11111111-1111-1111-1111-111111111111",
    title: "Auth Service epic",
    huly_equivalent_field: "epic",
    status: "todo",
  }),
  makeEntry({
    id: "tt-2",
    entity_type: "work_order",
    entity_id: "22222222-2222-2222-2222-222222222222",
    title: "Implement login endpoint",
    huly_equivalent_field: "task",
    status: "in_progress",
  }),
  makeEntry({
    id: "tt-3",
    entity_type: "work_order",
    entity_id: "33333333-3333-3333-3333-333333333333",
    title: "Add audit log table",
    huly_equivalent_field: "task",
    status: "review",
  }),
  makeEntry({
    id: "tt-4",
    entity_type: "work_order",
    entity_id: "44444444-4444-4444-4444-444444444444",
    title: "Ship CRUD API",
    huly_equivalent_field: "task",
    status: "done",
  }),
];

describe("TaskBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders cards in the correct Kanban columns based on status (VAL-CROSS-032)", async () => {
    listTaskTracking.mockResolvedValue(SAMPLE_ENTRIES);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service epic")).toBeInTheDocument();
    });

    // The "To Do" column should contain the epic card.
    const todoSection = screen.getByRole("region", { name: "To Do" });
    expect(todoSection).toHaveTextContent("Auth Service epic");

    // "In Progress" contains the login endpoint task.
    const inProgressSection = screen.getByRole("region", {
      name: "In Progress",
    });
    expect(inProgressSection).toHaveTextContent("Implement login endpoint");

    // "Review" contains the audit log task.
    const reviewSection = screen.getByRole("region", { name: "Review" });
    expect(reviewSection).toHaveTextContent("Add audit log table");

    // "Done" contains the shipped task.
    const doneSection = screen.getByRole("region", { name: "Done" });
    expect(doneSection).toHaveTextContent("Ship CRUD API");
  });

  it("shows both epics (feature_node) and tasks (work_order) in the board", async () => {
    listTaskTracking.mockResolvedValue(SAMPLE_ENTRIES);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service epic")).toBeInTheDocument();
    });

    // Epic badge present for feature_node entry.
    expect(screen.getByText("Epic")).toBeInTheDocument();
    // Task badge present for work_order entries (3 of them).
    expect(screen.getAllByText("Task")).toHaveLength(3);

    // Summary counts: 1 epic, 3 tasks.
    expect(screen.getByText("1 epic")).toBeInTheDocument();
    expect(screen.getByText("3 tasks")).toBeInTheDocument();
  });

  it("renders an empty state when no tasks exist (VAL-CROSS-032)", async () => {
    listTaskTracking.mockResolvedValue([]);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(
        screen.getByText(/No tasks yet/i),
      ).toBeInTheDocument();
    });
  });

  it("shows a loading state while fetching", () => {
    listTaskTracking.mockReturnValue(new Promise(() => {}));
    render(withProviders(<TaskBoard />));
    expect(screen.getByText(/Loading task board/i)).toBeInTheDocument();
  });

  it("shows an error state when the API fails", async () => {
    listTaskTracking.mockRejectedValue(new Error("boom"));
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByText(/Failed to load the task board/i)).toBeInTheDocument();
  });

  it("buckets entries with unknown statuses into an Other column", async () => {
    listTaskTracking.mockResolvedValue([
      makeEntry({
        id: "tt-99",
        title: "Weird status task",
        status: "blocked",
      }),
    ]);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(screen.getByText("Weird status task")).toBeInTheDocument();
    });
    const otherSection = screen.getByRole("region", {
      name: "Other statuses",
    });
    expect(otherSection).toHaveTextContent("Weird status task");
    // The status label is shown on cards in the Other column.
    expect(otherSection).toHaveTextContent("blocked");
  });

  it("fetches from /api/task-tracking via listTaskTracking", async () => {
    listTaskTracking.mockResolvedValue(SAMPLE_ENTRIES);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(listTaskTracking).toHaveBeenCalledWith();
    });
  });

  it("renders per-column count badges", async () => {
    listTaskTracking.mockResolvedValue(SAMPLE_ENTRIES);
    render(withProviders(<TaskBoard />));
    await waitFor(() => {
      expect(screen.getByText("Auth Service epic")).toBeInTheDocument();
    });
    const todoCount = screen.getByLabelText("To Do count");
    expect(todoCount).toHaveTextContent("1");
    const doneCount = screen.getByLabelText("Done count");
    expect(doneCount).toHaveTextContent("1");
  });
});

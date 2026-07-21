import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CommentList } from "../collab/comment-list";

const { listComments, createComment, deleteComment } = vi.hoisted(() => ({
  listComments: vi.fn(),
  createComment: vi.fn(),
  deleteComment: vi.fn(),
}));

vi.mock("@/lib/comments-api", () => ({
  listComments,
  createComment,
  deleteComment,
  CommentsApiError: class extends Error {
    status: number;
    constructor(msg: string, status: number) {
      super(msg);
      this.status = status;
    }
  },
}));

// Mock collab user to avoid localStorage issues in jsdom
vi.mock("@/lib/collab", () => ({
  getLocalUser: () => ({ id: "u1", name: "Alice", color: "#f97316" }),
  setLocalUserName: (name: string) => ({
    id: "u1",
    name,
    color: "#f97316",
  }),
}));

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const TOP_COMMENT = {
  id: "c1",
  entity_type: "requirement",
  entity_id: "req-1",
  parent_comment_id: null,
  author: "reviewer@forge.local",
  body: "This PRD needs more detail on the auth flow.",
  metadata: null,
  created_at: "2026-01-01T12:00:00Z",
  updated_at: "2026-01-01T12:00:00Z",
  replies: [
    {
      id: "c2",
      entity_type: "requirement",
      entity_id: "req-1",
      parent_comment_id: "c1",
      author: "author@forge.local",
      body: "I'll add a section on OAuth2.",
      metadata: null,
      created_at: "2026-01-01T13:00:00Z",
      updated_at: "2026-01-01T13:00:00Z",
      replies: [],
    },
  ],
};

describe("CommentList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listComments.mockResolvedValue([TOP_COMMENT]);
  });

  it("renders threaded comments with replies (VAL-COLLAB-005/011)", async () => {
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    await waitFor(() => {
      expect(screen.getByText("This PRD needs more detail on the auth flow.")).toBeInTheDocument();
    });
    // Reply is visible
    expect(screen.getByText("I'll add a section on OAuth2.")).toBeInTheDocument();
  });

  it("shows empty state when no comments exist", async () => {
    listComments.mockResolvedValue([]);
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    await waitFor(() => {
      expect(screen.getByText(/No comments yet/i)).toBeInTheDocument();
    });
  });

  it("can add a top-level comment (VAL-COLLAB-005)", async () => {
    const user = userEvent.setup();
    createComment.mockResolvedValue({
      id: "c3",
      entity_type: "requirement",
      entity_id: "req-1",
      parent_comment_id: null,
      author: "Alice",
      body: "Great PRD!",
      metadata: null,
      created_at: "2026-01-01T14:00:00Z",
      updated_at: "2026-01-01T14:00:00Z",
      replies: [],
    });
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    await waitFor(() => {
      expect(screen.getByPlaceholderText("Write a comment…")).toBeInTheDocument();
    });
    const textarea = screen.getByPlaceholderText("Write a comment…");
    await user.type(textarea, "Great PRD!");
    const addButton = screen.getByRole("button", { name: "Add comment" });
    await user.click(addButton);
    await waitFor(() => {
      expect(createComment).toHaveBeenCalledWith(
        expect.objectContaining({
          entity_type: "requirement",
          entity_id: "req-1",
          body: "Great PRD!",
        }),
      );
    });
  });

  it("can reply to an existing comment (VAL-COLLAB-011 threaded replies)", async () => {
    const user = userEvent.setup();
    createComment.mockResolvedValue({
      id: "c4",
      entity_type: "requirement",
      entity_id: "req-1",
      parent_comment_id: "c1",
      author: "Alice",
      body: "Agreed, more detail needed.",
      metadata: null,
      created_at: "2026-01-01T15:00:00Z",
      updated_at: "2026-01-01T15:00:00Z",
      replies: [],
    });
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    await waitFor(() => {
      expect(screen.getByText("This PRD needs more detail on the auth flow.")).toBeInTheDocument();
    });
    // Click the Reply button on the top-level comment
    const replyButtons = screen.getAllByRole("button", { name: "Reply" });
    await user.click(replyButtons[0]);
    // Type in the reply textarea
    const replyTextarea = screen.getByPlaceholderText("Write a reply…");
    await user.type(replyTextarea, "Agreed, more detail needed.");
    // Click Post reply
    const postButton = screen.getByRole("button", { name: "Post reply" });
    await user.click(postButton);
    await waitFor(() => {
      expect(createComment).toHaveBeenCalledWith(
        expect.objectContaining({
          parent_comment_id: "c1",
          body: "Agreed, more detail needed.",
        }),
      );
    });
  });

  it("shows loading state", () => {
    listComments.mockReturnValue(new Promise(() => {})); // never resolves
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    expect(screen.getByText(/Loading comments/i)).toBeInTheDocument();
  });

  it("shows error state on API failure", async () => {
    listComments.mockRejectedValue(new Error("network error"));
    render(withProviders(<CommentList entityType="requirement" entityId="req-1" />));
    await waitFor(() => {
      expect(screen.getByText(/Failed to load comments/i)).toBeInTheDocument();
    });
  });
});

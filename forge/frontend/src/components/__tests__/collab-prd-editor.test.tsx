import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Y from "yjs";

const { createRequirement, updateRequirement, getRequirement } = vi.hoisted(
  () => ({
    createRequirement: vi.fn(),
    updateRequirement: vi.fn(),
    getRequirement: vi.fn(),
  }),
);

vi.mock("@/lib/api", () => ({
  createRequirement,
  updateRequirement,
  getRequirement,
  ApiClientError: class extends Error {
    status: number;
    body: unknown;
    constructor(msg: string, status: number, body: unknown) {
      super(msg);
      this.status = status;
      this.body = body;
    }
  },
}));

// Mock the collab session to avoid real WebSocket connections
vi.mock("@/lib/collab", () => {
  function makeMockSession(docName: string) {
    const doc = new Y.Doc();
    const text = doc.getText("body");
    return {
      doc,
      text,
      user: { id: "u1", name: "Alice", color: "#f97316" },
      docName,
      awareness: {
        getStates: () => new Map(),
        on: () => {},
        off: () => {},
        setLocalStateField: () => {},
        getLocalState: () => ({}),
      },
      provider: { on: () => {}, off: () => {}, destroy: () => {} },
      setLocalPresence: () => {},
      setEditing: () => {},
      setCursor: () => {},
      getPresenceStates: () => new Map(),
      onPresenceChange: () => () => {},
      onTextChange: (cb: () => void) => {
        text.observe(cb);
        return () => text.unobserve(cb);
      },
      onStatusChange: () => () => {},
      destroy: () => {},
    };
  }
  return {
    createCollabSession: makeMockSession,
    getLocalUser: () => ({ id: "u1", name: "Alice", color: "#f97316" }),
    setLocalUserName: (name: string) => ({
      id: "u1",
      name,
      color: "#f97316",
    }),
    CollabSession: class {},
  };
});

// Mock CommentList
vi.mock("@/components/collab/comment-list", () => ({
  CommentList: () => null,
}));

import { CollaborativePrdEditor } from "../collab/collaborative-prd-editor";

function withProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

const REQ = {
  id: "req-1",
  title: "Auth Service",
  author: "alice@forge.local",
  content: "# Auth Service\n\nProvide OAuth2 login.",
  structured_fields: { stakeholders: ["security"] },
  status: "approved",
  version: 3,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

describe("CollaborativePrdEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders create mode with empty fields", () => {
    render(withProviders(<CollaborativePrdEditor mode="create" />));
    expect(screen.getByLabelText(/Title/i)).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/Write your PRD/i)).toBeInTheDocument();
  });

  it("loads existing PRD in edit mode and seeds Yjs text (VAL-COLLAB-008)", async () => {
    getRequirement.mockResolvedValue(REQ);
    render(withProviders(<CollaborativePrdEditor mode="edit" requirementId="req-1" />));
    await waitFor(() => {
      expect(screen.getByDisplayValue("Auth Service")).toBeInTheDocument();
    });
    // The content should be seeded into the editor
    const textarea = screen.getByRole("textbox", {
      name: /Markdown content/i,
    }) as HTMLTextAreaElement;
    await waitFor(() => {
      expect(textarea.value).toContain("Provide OAuth2 login.");
    });
  });

  it("shows presence bar in edit mode (VAL-COLLAB-004)", async () => {
    getRequirement.mockResolvedValue(REQ);
    render(withProviders(<CollaborativePrdEditor mode="edit" requirementId="req-1" />));
    await waitFor(() => {
      expect(screen.getByText(/Live collaboration active/i)).toBeInTheDocument();
    });
  });

  it("creates a new PRD on save in create mode", async () => {
    const user = userEvent.setup();
    createRequirement.mockResolvedValue({ ...REQ, id: "req-new" });
    render(withProviders(<CollaborativePrdEditor mode="create" />));
    const titleInput = screen.getByLabelText(/Title/i);
    await user.type(titleInput, "My New PRD");
    const textarea = screen.getByPlaceholderText(/Write your PRD/i);
    await user.type(textarea, "# Content here");
    const saveButton = screen.getByRole("button", { name: "Save" });
    await user.click(saveButton);
    await waitFor(() => {
      expect(createRequirement).toHaveBeenCalled();
    });
  });

  it("updates an existing PRD on save in edit mode", async () => {
    const user = userEvent.setup();
    getRequirement.mockResolvedValue(REQ);
    updateRequirement.mockResolvedValue(REQ);
    render(withProviders(<CollaborativePrdEditor mode="edit" requirementId="req-1" />));
    await waitFor(() => {
      expect(screen.getByDisplayValue("Auth Service")).toBeInTheDocument();
    });
    const saveButton = screen.getByRole("button", { name: "Save" });
    await user.click(saveButton);
    await waitFor(() => {
      expect(updateRequirement).toHaveBeenCalled();
    });
  });

  it("shows title validation error when saving without title", async () => {
    const user = userEvent.setup();
    render(withProviders(<CollaborativePrdEditor mode="create" />));
    const saveButton = screen.getByRole("button", { name: "Save" });
    await user.click(saveButton);
    expect(screen.getAllByText(/Title is required/i).length).toBeGreaterThanOrEqual(1);
  });
});

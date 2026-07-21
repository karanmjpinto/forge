import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, act, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as Y from "yjs";
import {
  CollaborativeEditor,
  type CollaborativeEditorHandle,
} from "../collab/collaborative-editor";
import type { CollabSession } from "@/lib/collab";

function makeSession(textContent = ""): CollabSession {
  const doc = new Y.Doc();
  const text = doc.getText("body");
  if (textContent) {
    text.insert(0, textContent);
  }
  const user = { id: "u1", name: "Alice", color: "#f97316" };
  const awareness = {
    getStates: () => new Map(),
    on: () => {},
    off: () => {},
    setLocalStateField: () => {},
    getLocalState: () => ({}),
  };
  return {
    doc,
    text,
    user,
    docName: "test/doc",
    awareness,
    provider: { on: () => {}, off: () => {}, destroy: () => {} } as never,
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
  } as unknown as CollabSession;
}

describe("CollaborativeEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the initial Yjs text content", () => {
    const session = makeSession("Hello world");
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(textarea.value).toBe("Hello world");
  });

  it("updates Yjs text when user types (VAL-COLLAB-009 CRDT merge)", async () => {
    const user = userEvent.setup();
    const session = makeSession("Hello");
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    await user.click(textarea);
    await user.keyboard(" world");
    expect(session.text.toString()).toBe("Hello world");
  });

  it("updates textarea when Yjs text changes remotely (VAL-COLLAB-002)", () => {
    const session = makeSession("Initial");
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(textarea.value).toBe("Initial");
    // Simulate remote update
    act(() => {
      session.doc.transact(() => {
        session.text.delete(0, session.text.length);
        session.text.insert(0, "Remote update");
      }, "remote-user");
    });
    expect(textarea.value).toBe("Remote update");
  });

  it("broadcasts cursor position via awareness (VAL-COLLAB-003)", async () => {
    const user = userEvent.setup();
    const setCursorSpy = vi.fn();
    const session = makeSession("Hello world");
    session.setCursor = setCursorSpy;
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    await user.click(textarea);
    // Place cursor at position 5
    textarea.setSelectionRange(5, 5);
    // Trigger select event
    textarea.dispatchEvent(new Event("select", { bubbles: true }));
    await waitFor(() => {
      expect(setCursorSpy).toHaveBeenCalled();
    });
  });

  it("sets editing flag on focus and clears on blur (VAL-COLLAB-004)", async () => {
    const user = userEvent.setup();
    const setEditingSpy = vi.fn();
    const session = makeSession("Hello");
    session.setEditing = setEditingSpy;
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    await user.click(textarea);
    expect(setEditingSpy).toHaveBeenCalledWith(true);
    await user.tab();
    expect(setEditingSpy).toHaveBeenLastCalledWith(false);
  });

  it("exposes imperative handle for focus and insertAtCursor", async () => {
    const session = makeSession("Hello");
    const ref = { current: null } as { current: CollaborativeEditorHandle | null };
    render(<CollaborativeEditor session={session} ref={ref} />);
    await waitFor(() => expect(ref.current).not.toBeNull());
    // Focus and place cursor at end before inserting
    ref.current!.focus();
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    textarea.setSelectionRange(5, 5);
    ref.current!.insertAtCursor(" world");
    expect(session.text.toString()).toBe("Hello world");
    expect(ref.current!.getValue()).toBe("Hello world");
  });

  it("handles deletion in the textarea and syncs to Yjs", async () => {
    const session = makeSession("Hello world");
    render(<CollaborativeEditor session={session} />);
    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    // Simulate user selecting " world" and deleting it by firing a
    // change event with the new (shorter) value (jsdom doesn't handle
    // selection-based backspace reliably with userEvent).
    fireEvent.change(textarea, { target: { value: "Hello", selectionStart: 5 } });
    await waitFor(() => {
      expect(session.text.toString()).toBe("Hello");
    });
  });
});

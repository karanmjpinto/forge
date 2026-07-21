import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { PresenceBar } from "../collab/presence-bar";
import type { CollabSession, PresenceState } from "@/lib/collab";

function makeSession(overrides: Partial<CollabSession> = {}): CollabSession {
  const user = { id: "u1", name: "Alice", color: "#f97316" };
  const awareness = {
    getStates: () => new Map(),
    on: () => {},
    off: () => {},
    setLocalStateField: () => {},
    getLocalState: () => ({}),
  };
  return {
    user,
    docName: "test/doc",
    getPresenceStates: () => new Map<number, PresenceState>(),
    onPresenceChange: (cb: () => void) => {
      // immediately call to simulate initial presence
      cb();
      return () => {};
    },
    awareness,
    ...overrides,
  } as unknown as CollabSession;
}

describe("PresenceBar", () => {
  it("shows 'No one online' when no users are present", () => {
    const session = makeSession({
      getPresenceStates: () => new Map(),
      onPresenceChange: () => () => {},
    });
    render(<PresenceBar session={session} />);
    expect(screen.getByText("No one online")).toBeInTheDocument();
  });

  it("shows online users with colored avatars (VAL-COLLAB-004)", () => {
    const states = new Map<number, PresenceState>([
      [
        1,
        {
          user: { id: "u1", name: "Alice", color: "#f97316" },
          editing: false,
          cursor: null,
          selection: null,
        },
      ],
      [
        2,
        {
          user: { id: "u2", name: "Bob", color: "#3b82f6" },
          editing: true,
          cursor: 5,
          selection: null,
        },
      ],
    ]);
    const session = makeSession({
      getPresenceStates: () => states,
      onPresenceChange: (cb: () => void) => {
        cb();
        return () => {};
      },
    });
    render(<PresenceBar session={session} />);
    expect(screen.getByText("Alice")).toBeInTheDocument();
    expect(screen.getByText("Bob")).toBeInTheDocument();
    expect(screen.getByText("(you)")).toBeInTheDocument(); // Alice is local
    // Bob is editing
    expect(screen.getByText("editing")).toBeInTheDocument();
    // 2 online
    expect(screen.getByText(/2 online/)).toBeInTheDocument();
  });

  it("marks the local user with (you) label", () => {
    const states = new Map<number, PresenceState>([
      [
        1,
        {
          user: { id: "u1", name: "Alice", color: "#f97316" },
          editing: false,
          cursor: null,
          selection: null,
        },
      ],
    ]);
    const session = makeSession({
      getPresenceStates: () => states,
      onPresenceChange: (cb: () => void) => {
        cb();
        return () => {};
      },
    });
    render(<PresenceBar session={session} />);
    expect(screen.getByText(/Alice/)).toBeInTheDocument();
    expect(screen.getByText("(you)")).toBeInTheDocument();
  });
});

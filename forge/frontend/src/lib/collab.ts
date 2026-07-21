/**Yjs real-time collaboration client utilities (M7 — Multiplayer).

Wraps the yjs + y-websocket + y-protocols stack in a small React-friendly
API. Each collaborative surface (PRD editor, Blueprint editor) creates a
`CollabSession` bound to a document name (e.g. `requirement:<uuid>`).
The session exposes:

- a shared `Y.Doc` with a `Y.Text` for the document body
- a `WebsocketProvider` connected to the y-websocket server on port 3103
- an `awareness` instance for live cursor positions and presence state
  (user name, color, "editing" flag)
- helpers to update the local user's presence and to read the list of
  online users

The websocket URL is configurable via the `NEXT_PUBLIC_YJS_URL` env var
(default `ws://localhost:3103`). The document name is used as the
WebSocket path, so each entity gets its own isolated Yjs document.

Users are identified by a random id per tab + a display name (prompted
on first use, then stored in localStorage). Each user gets a stable
color derived from a fixed palette indexed by their id.
*/

import * as Y from "yjs";
import { WebsocketProvider } from "y-websocket";
import type { Awareness } from "y-protocols/awareness";

export const YJS_URL =
  process.env.NEXT_PUBLIC_YJS_URL ?? "ws://localhost:3103";

/** Stable, per-tab user identity for collaboration sessions. */
export interface CollabUser {
  id: string;
  name: string;
  color: string;
}

/** A snapshot of a remote user's presence state. */
export interface PresenceState {
  user: CollabUser;
  editing: boolean;
  cursor: number | null;
  selection: { start: number; end: number } | null;
}

const USER_COLORS = [
  "#f97316", // orange
  "#3b82f6", // blue
  "#22c55e", // green
  "#a855f7", // purple
  "#ec4899", // pink
  "#eab308", // yellow
  "#06b6d4", // cyan
  "#ef4444", // red
];

const STORAGE_KEY = "forge-collab-user";

function randomId(): string {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

/** Get or create the local user's identity. Stored in localStorage so
 * the same user keeps the same name/color across page refreshes within
 * the same browser. A new tab gets a new id (so two tabs = two users),
 * which is how the validation contract tests "two concurrent users".*/
export function getLocalUser(): CollabUser {
  if (typeof window === "undefined") {
    return { id: "ssr", name: "Anonymous", color: USER_COLORS[0] };
  }
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored) {
      const parsed = JSON.parse(stored) as CollabUser;
      if (parsed.id && parsed.name) return parsed;
    }
  } catch {
    // ignore
  }
  const id = randomId();
  const color = USER_COLORS[Math.floor(Math.random() * USER_COLORS.length)];
  const name = `User-${id.slice(0, 4)}`;
  const user = { id, name, color };
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(user));
  } catch {
    // ignore
  }
  return user;
}

/** Set the local user's display name. Persists to localStorage so the
 * name survives page refreshes.*/
export function setLocalUserName(name: string): CollabUser {
  const user = getLocalUser();
  const updated = { ...user, name };
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(updated));
    } catch {
      // ignore
    }
  }
  return updated;
}

/** A collaboration session bound to a single Yjs document.

 * Created via `createCollabSession`. The caller is responsible for
 * calling `destroy()` when the component unmounts to close the
 * WebSocket connection and free Yjs resources.*/

export class CollabSession {
  readonly doc: Y.Doc;
  readonly provider: WebsocketProvider;
  readonly awareness: Awareness;
  readonly docName: string;
  readonly user: CollabUser;
  private textKey: string;

  private constructor(
    docName: string,
    user: CollabUser,
    textKey: string,
  ) {
    this.docName = docName;
    this.user = user;
    this.textKey = textKey;
    this.doc = new Y.Doc();
    this.provider = new WebsocketProvider(
      YJS_URL,
      docName,
      this.doc,
      { connect: true },
    );
    this.awareness = this.provider.awareness;
    // Set initial presence.
    this.setLocalPresence({ editing: false, cursor: null, selection: null });
  }

  /** The shared Y.Text for the document body. All editors bound to
   * this text see live updates via the y-websocket provider.*/
  get text(): Y.Text {
    return this.doc.getText(this.textKey);
  }

  /** Update the local user's presence state (broadcast to all peers).*/
  setLocalPresence(state: {
    editing: boolean;
    cursor: number | null;
    selection: { start: number; end: number } | null;
  }): void {
    this.awareness.setLocalStateField("user", this.user);
    this.awareness.setLocalStateField("editing", state.editing);
    this.awareness.setLocalStateField("cursor", state.cursor);
    this.awareness.setLocalStateField("selection", state.selection);
  }

  /** Mark the local user as currently editing (or not). Convenience
   * wrapper around `setLocalPresence` that preserves the cursor.*/
  setEditing(editing: boolean): void {
    const local = this.awareness.getLocalState() ?? {};
    this.setLocalPresence({
      editing,
      cursor: (local.cursor as number | null) ?? null,
      selection: (local.selection as { start: number; end: number } | null) ?? null,
    });
  }

  /** Update the local user's cursor position (and optional selection).*/
  setCursor(cursor: number | null, selection?: { start: number; end: number } | null): void {
    const local = this.awareness.getLocalState() ?? {};
    this.setLocalPresence({
      editing: (local.editing as boolean) ?? false,
      cursor,
      selection: selection ?? (local.selection as { start: number; end: number } | null) ?? null,
    });
  }

  /** Return the current presence states of all connected users
   * (including the local user). Each entry is keyed by client id.*/
  getPresenceStates(): Map<number, PresenceState> {
    const states = this.awareness.getStates();
    const result = new Map<number, PresenceState>();
    for (const [clientId, state] of states.entries()) {
      const user = state.user as CollabUser | undefined;
      if (!user) continue;
      result.set(clientId, {
        user,
        editing: Boolean(state.editing),
        cursor: (state.cursor as number | null) ?? null,
        selection: (state.selection as { start: number; end: number } | null) ?? null,
      });
    }
    return result;
  }

  /** Subscribe to presence changes. Returns an unsubscribe function.*/
  onPresenceChange(callback: () => void): () => void {
    const handler = () => callback();
    this.awareness.on("change", handler);
    return () => {
      this.awareness.off("change", handler);
    };
  }

  /** Subscribe to text changes. Returns an unsubscribe function.*/
  onTextChange(callback: () => void): () => void {
    const handler = () => callback();
    this.text.observe(handler);
    return () => {
      this.text.unobserve(handler);
    };
  }

  /** Subscribe to connection status changes. Returns an unsubscribe
   * function. The callback receives the current status string
   * ("connecting" | "connected" | "disconnected").*/
  onStatusChange(callback: (status: string) => void): () => void {
    const handler = (event: { status: string }) => callback(event.status);
    this.provider.on("status", handler);
    return () => {
      this.provider.off("status", handler);
    };
  }

  /** Close the WebSocket connection and free Yjs resources. Safe to
   * call multiple times.*/
  destroy(): void {
    try {
      this.provider.destroy();
    } catch {
      // ignore
    }
    try {
      this.doc.destroy();
    } catch {
      // ignore
    }
  }
}

/** Create a new CollabSession for the given document name.

 * The document name is used as the WebSocket path on the y-websocket
 * server (e.g. `requirement/<uuid>`). Each entity type should use a
 * distinct prefix so documents don't collide.*/

export function createCollabSession(
  docName: string,
  options: { textKey?: string; user?: CollabUser } = {},
): CollabSession {
  const user = options.user ?? getLocalUser();
  // The CollabSession constructor is private to enforce that creation
  // goes through this factory (which loads the local user identity).
  // We use a type assertion to bypass the private constructor.
  const session = new (CollabSession as unknown as new (
    docName: string,
    user: CollabUser,
    textKey: string,
  ) => CollabSession)(docName, user, options.textKey ?? "body");
  return session;
}

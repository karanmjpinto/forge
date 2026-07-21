/**Comments API client (M7 — Multiplayer).

Thin wrapper around the Forge API comments endpoints. Comments are
canonical in Forge Postgres so they persist across Yjs document
restarts and are visible to any user who opens the node
(VAL-COLLAB-006). Threaded replies are supported via `parent_comment_id`
(VAL-COLLAB-011).
*/

import type { CommentEntityType, Comment, CommentCreateInput } from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:3100";

export class CommentsApiError extends Error {
  status: number;
  body: unknown;
  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.name = "CommentsApiError";
    this.status = status;
    this.body = body;
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      body = await res.text();
    }
    throw new CommentsApiError(`Comments API ${res.status}`, res.status, body);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

/**List comments, optionally filtered by entity. Returns a threaded tree
 * by default (top-level comments with nested replies). Pass
 * `threaded=false` for a flat list.*/
export async function listComments(params: {
  entityType?: CommentEntityType;
  entityId?: string;
  threaded?: boolean;
} = {}): Promise<Comment[]> {
  const url = new URL(`${API_BASE}/api/comments`);
  if (params.entityType) url.searchParams.set("entity_type", params.entityType);
  if (params.entityId) url.searchParams.set("entity_id", params.entityId);
  if (params.threaded === false) url.searchParams.set("threaded", "false");
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<Comment[]>(res);
}

/**Retrieve a single comment with its threaded replies.*/
export async function getComment(id: string): Promise<Comment> {
  const res = await fetch(`${API_BASE}/api/comments/${id}`, {
    cache: "no-store",
  });
  return handle<Comment>(res);
}

/**Create a comment or threaded reply. If `parent_comment_id` is
 * provided, the comment is appended as a reply to that parent;
 * otherwise it's a top-level comment on the entity.*/
export async function createComment(
  input: CommentCreateInput,
): Promise<Comment> {
  const res = await fetch(`${API_BASE}/api/comments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<Comment>(res);
}

/**Update a comment's body or metadata. Author and anchors are
 * immutable after creation.*/
export async function updateComment(
  id: string,
  input: { body?: string; metadata?: Record<string, unknown>; actor?: string },
): Promise<Comment> {
  const res = await fetch(`${API_BASE}/api/comments/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<Comment>(res);
}

/**Delete a comment and (via ON DELETE CASCADE) its replies.*/
export async function deleteComment(
  id: string,
  actor?: string,
): Promise<void> {
  const url = new URL(`${API_BASE}/api/comments/${id}`);
  if (actor) url.searchParams.set("actor", actor);
  const res = await fetch(url.toString(), { method: "DELETE" });
  await handle<void>(res);
}

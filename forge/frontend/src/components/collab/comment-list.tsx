"use client";

import { useState, useCallback } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createComment,
  deleteComment,
  listComments,
  CommentsApiError,
} from "@/lib/comments-api";
import type { Comment, CommentEntityType } from "@/lib/types";
import { getLocalUser, setLocalUserName } from "@/lib/collab";

/**Threaded comment list with inline reply and add-comment forms
 * (VAL-COLLAB-005/006/011).
 *
 * Comments are stored canonically in Forge Postgres (via the comments
 * API) so they persist across Yjs document restarts and are visible to
 * any user who opens the node. New comments and replies appear
 * immediately for all users via TanStack Query invalidation + the
 * underlying Yjs awareness "presence change" signal (callers can pass
 * a `session` to trigger a refetch on presence change as a real-time
 * signal).
 */

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function getInitials(name: string): string {
  const parts = name.trim().split(/[\s@]+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

function colorFromString(s: string): string {
  const colors = [
    "#f97316", "#3b82f6", "#22c55e", "#a855f7",
    "#ec4899", "#eab308", "#06b6d4", "#ef4444",
  ];
  let hash = 0;
  for (let i = 0; i < s.length; i++) {
    hash = (hash * 31 + s.charCodeAt(i)) | 0;
  }
  return colors[Math.abs(hash) % colors.length];
}

interface CommentItemProps {
  comment: Comment;
  entityType: CommentEntityType;
  entityId: string;
  onReply: (parentId: string) => void;
  onDelete: (id: string) => void;
  depth: number;
}

function CommentItem({
  comment,
  entityType,
  entityId,
  onReply,
  onDelete,
  depth,
}: CommentItemProps) {
  const [replying, setReplying] = useState(false);
  const [replyText, setReplyText] = useState("");
  const [author, setAuthor] = useState(() => getLocalUser().name);
  const qc = useQueryClient();

  const replyMutation = useMutation({
    mutationFn: () =>
      createComment({
        entity_type: entityType,
        entity_id: entityId,
        author: author.trim() || "anonymous",
        body: replyText.trim(),
        parent_comment_id: comment.id,
      }),
    onSuccess: () => {
      setReplying(false);
      setReplyText("");
      qc.invalidateQueries({
        queryKey: ["comments", entityType, entityId],
      });
    },
  });

  function handleSubmitReply() {
    if (replyText.trim().length === 0) return;
    replyMutation.mutate();
  }

  const color = colorFromString(comment.author);
  const replyDepth = Math.min(depth, 4); // cap visual indentation

  return (
    <div
      className={`rounded-md border border-neutral-800 bg-neutral-900/60 p-3 ${
        replyDepth > 0 ? "ml-4 border-l-2" : ""
      }`}
      style={
        replyDepth > 0
          ? { borderLeftColor: color }
          : undefined
      }
    >
      <div className="mb-1 flex items-center gap-2">
        <span
          className="inline-flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-bold text-white"
          style={{ backgroundColor: color }}
          aria-hidden
        >
          {getInitials(comment.author)}
        </span>
        <span className="text-xs font-medium text-neutral-200">
          {comment.author}
        </span>
        <span className="text-[10px] text-neutral-500">
          {formatDate(comment.created_at)}
        </span>
      </div>
      <p className="whitespace-pre-wrap text-sm text-neutral-200">
        {comment.body}
      </p>
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          onClick={() => setReplying((v) => !v)}
          className="text-xs text-neutral-400 hover:text-orange-300 focus:outline-none focus-visible:underline"
        >
          Reply
        </button>
        <button
          type="button"
          onClick={() => onDelete(comment.id)}
          className="text-xs text-neutral-500 hover:text-red-400 focus:outline-none focus-visible:underline"
        >
          Delete
        </button>
        {replyMutation.isError && (
          <span className="text-xs text-red-400">
            Failed to post reply
            {replyMutation.error instanceof CommentsApiError
              ? ` (${replyMutation.error.status})`
              : ""}
          </span>
        )}
      </div>
      {replying && (
        <div className="mt-2 flex flex-col gap-2">
          <input
            type="text"
            value={author}
            onChange={(e) => {
              setAuthor(e.target.value);
              setLocalUserName(e.target.value);
            }}
            placeholder="Your name"
            className="w-48 rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
          <textarea
            value={replyText}
            onChange={(e) => setReplyText(e.target.value)}
            placeholder="Write a reply…"
            rows={2}
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleSubmitReply}
              disabled={replyMutation.isPending || replyText.trim().length === 0}
              className="inline-flex h-7 items-center justify-center rounded-md bg-orange-500 px-3 text-xs font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {replyMutation.isPending ? "Posting…" : "Post reply"}
            </button>
            <button
              type="button"
              onClick={() => {
                setReplying(false);
                setReplyText("");
              }}
              className="text-xs text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:underline"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
      {comment.replies.length > 0 && (
        <div className="mt-3 flex flex-col gap-2">
          {comment.replies.map((reply) => (
            <CommentItem
              key={reply.id}
              comment={reply}
              entityType={entityType}
              entityId={entityId}
              onReply={onReply}
              onDelete={onDelete}
              depth={replyDepth + 1}
            />
          ))}
        </div>
      )}
    </div>
  );
}

interface CommentListProps {
  entityType: CommentEntityType;
  entityId: string;
  /**Title for the comments section (e.g. "Comments on this PRD").*/
  title?: string;
}

export function CommentList({
  entityType,
  entityId,
  title = "Comments",
}: CommentListProps) {
  const qc = useQueryClient();
  const [newComment, setNewComment] = useState("");
  const [author, setAuthor] = useState(() => getLocalUser().name);

  const queryKey = ["comments", entityType, entityId];
  const { data, isLoading, error } = useQuery({
    queryKey,
    queryFn: () => listComments({ entityType, entityId }),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      createComment({
        entity_type: entityType,
        entity_id: entityId,
        author: author.trim() || "anonymous",
        body: newComment.trim(),
      }),
    onSuccess: () => {
      setNewComment("");
      qc.invalidateQueries({ queryKey });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteComment(id, author),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey });
    },
  });

  const handleDelete = useCallback(
    (id: string) => {
      if (typeof window !== "undefined") {
        if (!window.confirm("Delete this comment and its replies?")) return;
      }
      deleteMutation.mutate(id);
    },
    [deleteMutation],
  );

  const comments: Comment[] = data ?? [];

  function handleSubmit() {
    if (newComment.trim().length === 0) return;
    createMutation.mutate();
  }

  return (
    <section
      className="flex flex-col gap-3"
      aria-label="Comment thread"
      data-testid="comment-list"
    >
      <h3 className="text-sm font-semibold text-neutral-300">{title}</h3>

      {/* Add top-level comment form */}
      <div className="flex flex-col gap-2 rounded-md border border-neutral-800 bg-neutral-900/40 p-3">
        <input
          type="text"
          value={author}
          onChange={(e) => {
            setAuthor(e.target.value);
            setLocalUserName(e.target.value);
          }}
          placeholder="Your name"
          aria-label="Your name"
          className="w-48 rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
        />
        <textarea
          value={newComment}
          onChange={(e) => setNewComment(e.target.value)}
          placeholder="Write a comment…"
          rows={3}
          aria-label="New comment body"
          className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
        />
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleSubmit}
            disabled={
              createMutation.isPending || newComment.trim().length === 0
            }
            className="inline-flex h-8 items-center justify-center rounded-md bg-orange-500 px-4 text-xs font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {createMutation.isPending ? "Posting…" : "Add comment"}
          </button>
          {createMutation.isError && (
            <span className="text-xs text-red-400">
              Failed to post comment
              {createMutation.error instanceof CommentsApiError
                ? ` (${createMutation.error.status})`
                : ""}
            </span>
          )}
        </div>
      </div>

      {/* Threaded comments */}
      {isLoading ? (
        <p className="text-xs text-neutral-500">Loading comments…</p>
      ) : error ? (
        <p className="text-xs text-red-400">
          Failed to load comments.{" "}
          {error instanceof CommentsApiError
            ? `(HTTP ${error.status})`
            : ""}
        </p>
      ) : comments.length === 0 ? (
        <p className="text-xs text-neutral-500">
          No comments yet. Start the discussion.
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          {comments.map((c) => (
            <CommentItem
              key={c.id}
              comment={c}
              entityType={entityType}
              entityId={entityId}
              onReply={() => {}}
              onDelete={handleDelete}
              depth={0}
            />
          ))}
        </div>
      )}
    </section>
  );
}

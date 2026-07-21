"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  createRequirement,
  updateRequirement,
  getRequirement,
  ApiClientError,
} from "@/lib/api";
import type { Requirement, StructuredFields } from "@/lib/types";
import { StructuredFieldsForm } from "../structured-fields-form";
import { useCollabSession } from "./use-collab-session";
import { CollaborativeEditor } from "./collaborative-editor";
import { PresenceBar } from "./presence-bar";
import { CommentList } from "./comment-list";

/**Collaborative PRD editor (M7 — Multiplayer).
 *
 * Wraps the existing PRD editor flow with Yjs real-time collaboration.
 * In edit mode (existing PRD), the markdown body and structured fields
 * are bound to a Yjs document so multiple users see each other's
 * edits live (VAL-COLLAB-008 — collaboration works on Requirements).
 *
 * In create mode (new PRD), there's no shared document yet (no id),
 * so collaboration is only available after the first save. The editor
 * falls back to a plain textarea in create mode.
 *
 * The presence bar (VAL-COLLAB-004) and comment thread
 * (VAL-COLLAB-005/006/011) are shown in edit mode.
 */

interface Props {
  mode: "create" | "edit";
  requirementId?: string;
}

export function CollaborativePrdEditor({ mode, requirementId }: Props) {
  const router = useRouter();
  const docName = mode === "edit" && requirementId
    ? `requirement/${requirementId}`
    : null;
  const session = useCollabSession(docName);

  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  const [content, setContent] = useState("");
  const [structured, setStructured] = useState<StructuredFields>({});
  const [loaded, setLoaded] = useState(mode === "create");
  const [error, setError] = useState<string | null>(null);
  const [titleTouched, setTitleTouched] = useState(false);

  const query = useQuery({
    queryKey: ["requirement", requirementId],
    enabled: mode === "edit" && !!requirementId,
    queryFn: () => getRequirement(requirementId as string),
  });

  // Initialize local state from the loaded PRD (same pattern as the
  // non-collaborative PrdEditor — derived state during render).
  if (mode === "edit" && query.data && !loaded) {
    const r = query.data as Requirement;
    setTitle(r.title);
    setAuthor(r.author);
    setStructured(r.structured_fields ?? {});
    setLoaded(true);
  }

  // Seed the Yjs text from the API content once both are available.
  // Only seed if the Yjs text is empty (so we don't overwrite
  // concurrent edits from other users who joined earlier).
  useEffect(() => {
    if (mode === "edit" && query.data && session) {
      const yText = session.text;
      const current = yText.toString();
      if (current.length === 0 && query.data.content) {
        session.doc.transact(() => {
          yText.insert(0, query.data.content);
        }, "system-seed");
      }
    }
  }, [mode, query.data, session]);

  const titleError = titleTouched && title.trim().length === 0;

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (title.trim().length === 0) {
        throw new Error("Title is required");
      }
      if (content.trim().length === 0) {
        throw new Error("Markdown content is required");
      }
      const sf = Object.keys(structured).length > 0 ? structured : undefined;
      if (mode === "create") {
        return createRequirement({
          title: title.trim(),
          content,
          author: author.trim() || "anonymous",
          structured_fields: sf,
        });
      }
      return updateRequirement(requirementId as string, {
        title: title.trim(),
        content,
        structured_fields: sf,
        actor: author.trim() || undefined,
      });
    },
    onSuccess: (req: Requirement) => {
      router.push(`/requirements/${req.id}`);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiClientError) {
        setError(`Save failed (${err.status}): ${JSON.stringify(err.body)}`);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Save failed");
      }
    },
  });

  function handleSave() {
    setTitleTouched(true);
    if (title.trim().length === 0) {
      setError("Title is required");
      return;
    }
    setError(null);
    saveMutation.mutate();
  }

  if (mode === "edit" && query.isLoading) {
    return <p className="text-sm text-neutral-500">Loading PRD…</p>;
  }
  if (mode === "edit" && query.isError) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load PRD. It may not exist or has been removed.
      </div>
    );
  }
  if (!loaded) {
    return <p className="text-sm text-neutral-500">Preparing editor…</p>;
  }

  const saving = saveMutation.isPending;

  return (
    <div className="flex flex-col gap-6">
      {/* Presence + collaboration status */}
      {session && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-neutral-800 bg-neutral-900/40 px-3 py-2">
          <PresenceBar session={session} />
          <span className="text-xs text-neutral-500">
            Live collaboration active — edits sync in real time
          </span>
        </div>
      )}

      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex-1">
          <label
            htmlFor="prd-title"
            className="mb-1 block text-sm font-medium text-neutral-200"
          >
            Title <span className="text-red-400">*</span>
            <span className="ml-1 text-xs font-normal text-neutral-500">
              (required)
            </span>
          </label>
          <input
            id="prd-title"
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => setTitleTouched(true)}
            placeholder="e.g. User authentication service"
            required
            aria-required="true"
            aria-invalid={titleError}
            className={`w-full rounded-md border bg-neutral-900 px-3 py-2 text-base text-neutral-100 placeholder:text-neutral-600 focus:outline-none focus:ring-1 ${
              titleError
                ? "border-red-500 focus:border-red-500 focus:ring-red-500"
                : "border-neutral-700 focus:border-orange-500 focus:ring-orange-500"
            }`}
          />
          {titleError && (
            <p role="alert" className="mt-1 text-xs text-red-400">
              Title is required to save the PRD.
            </p>
          )}
        </div>
        <div className="w-48">
          <label
            htmlFor="prd-author"
            className="mb-1 block text-sm font-medium text-neutral-200"
          >
            Author
          </label>
          <input
            id="prd-author"
            type="text"
            value={author}
            onChange={(e) => setAuthor(e.target.value)}
            placeholder="your name"
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
        </div>
      </div>

      <StructuredFieldsForm initial={structured} onChange={setStructured} />

      {session ? (
        <CollaborativeEditor
          session={session}
          id="prd-content"
          label="Markdown content (live collaboration)"
          placeholder="# Write your PRD here…"
          rows={16}
          onChange={setContent}
        />
      ) : (
        <div>
          <label
            htmlFor="prd-content"
            className="mb-1 block text-sm font-medium text-neutral-200"
          >
            Markdown content
          </label>
          <textarea
            id="prd-content"
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="# Write your PRD here…"
            rows={16}
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 font-mono text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-900 bg-red-950/40 p-3 text-sm text-red-200"
        >
          {error}
        </div>
      )}

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={handleSave}
          disabled={saving}
          className="inline-flex h-10 items-center justify-center rounded-md bg-orange-500 px-6 text-sm font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {saving ? "Saving…" : "Save"}
        </button>
        <button
          type="button"
          onClick={() => router.back()}
          className="inline-flex h-10 items-center justify-center rounded-md border border-neutral-700 px-5 text-sm font-medium text-neutral-200 transition-colors hover:bg-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
        >
          Cancel
        </button>
        {mode === "edit" && (
          <span className="text-xs text-neutral-500">
            Saving creates a new version (version increments).
          </span>
        )}
      </div>

      {/* Comment thread (edit mode only — needs a persisted entity id) */}
      {mode === "edit" && requirementId && (
        <CommentList
          entityType="requirement"
          entityId={requirementId}
          title="Comments on this PRD"
        />
      )}
    </div>
  );
}

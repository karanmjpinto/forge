"use client";

import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { updateFeatureNode, ApiClientError } from "@/lib/api";
import { useCollabSession } from "./use-collab-session";
import { CollaborativeEditor } from "./collaborative-editor";
import { PresenceBar } from "./presence-bar";

/**Collaborative architectural-notes editor for a Feature Node
 * (VAL-COLLAB-001/002/008 — collaboration works on Blueprints).
 *
 * Multiple users viewing the same Feature Node see each other's edits
 * to the architectural_notes field in real time, with live cursors and
 * presence indicators. The Yjs document name is
 * `feature_node/<uuid>:architectural_notes` so it's isolated from the
 * PRD editor documents.
 *
 * Saving writes the current Yjs text back to the canonical Forge API
 * (PUT /api/feature-nodes/<id>). The API remains the source of truth
 * for non-collaborative views; Yjs is the real-time transport.
 */

interface Props {
  nodeId: string;
  initialNotes: string;
}

export function CollaborativeArchitecturalNotes({ nodeId, initialNotes }: Props) {
  const qc = useQueryClient();
  const docName = `feature_node/${nodeId}:architectural_notes`;
  const session = useCollabSession(docName);
  const [savedNotice, setSavedNotice] = useState(false);

  // Seed the Yjs text from the API content on first join (if empty).
  useEffect(() => {
    if (session) {
      const yText = session.text;
      if (yText.toString().length === 0 && initialNotes) {
        session.doc.transact(() => {
          yText.insert(0, initialNotes);
        }, "system-seed");
      }
    }
  }, [session, initialNotes]);

  const saveMutation = useMutation({
    mutationFn: async (notes: string) => {
      // Only update the architectural_notes field (the editable field
      // in this collaborative editor). Other fields are preserved by
      // the backend PATCH endpoint.
      return updateFeatureNode(nodeId, {
        architectural_notes: notes,
        actor: "collab-user",
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["feature-node", nodeId] });
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 2000);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiClientError) {
        console.error("Save failed", err.status, err.body);
      }
    },
  });

  function handleSave() {
    if (!session) return;
    saveMutation.mutate(session.text.toString());
  }

  if (!session) {
    return (
      <div className="whitespace-pre-wrap text-sm text-neutral-300">
        {initialNotes || "—"}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <PresenceBar session={session} />
      <CollaborativeEditor
        session={session}
        label="Architectural Notes (live collaboration)"
        placeholder="Document architecture, constraints, and design decisions…"
        rows={8}
      />
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={handleSave}
          disabled={saveMutation.isPending}
          className="inline-flex h-8 items-center justify-center rounded-md bg-orange-500 px-4 text-xs font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {saveMutation.isPending ? "Saving…" : "Save notes"}
        </button>
        {savedNotice && (
          <span className="text-xs text-green-400">Saved</span>
        )}
        {saveMutation.isError && (
          <span className="text-xs text-red-400">Save failed</span>
        )}
      </div>
    </div>
  );
}

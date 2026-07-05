"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveFeatureNodes,
  extractFeatureNodes,
  listRequirements,
  rejectFeatureNodes,
} from "@/lib/api";
import type { ProposedNodeSpec } from "@/lib/types";

const STATUS_STYLES: Record<string, string> = {
  proposed: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  rejected: "bg-red-900 text-red-200",
};

interface BlueprintExtractionProps {
  /**Optional callback after a successful approval (e.g. refresh tree).*/
  onApproved?: () => void;
  onRejected?: () => void;
}

/**Blueprint extraction panel: trigger LLM extraction from an approved PRD,
 * then approve or reject the proposed Feature Node tree
 * (VAL-BLUEPRINT-001/003/004/005/006/016/017).
 *
 * The extraction endpoint returns a thread_id and a proposed_tree (flat
 * list with temp IDs and parent_temp_id). The approve/reject endpoints
 * resume the LangGraph workflow from the interrupt() gate.
 *
 * Rejection does NOT persist any nodes; re-extraction produces a new tree
 * without overwriting rejected nodes (VAL-BLUEPRINT-006).*/

export function BlueprintExtraction({
  onApproved,
  onRejected,
}: BlueprintExtractionProps) {
  const qc = useQueryClient();
  const [requirementId, setRequirementId] = useState("");
  const [approver, setApprover] = useState("reviewer@forge.local");
  const [threadId, setThreadId] = useState<string | null>(null);
  const [proposedTree, setProposedTree] = useState<ProposedNodeSpec[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const { data: reqData } = useQuery({
    queryKey: ["requirements"],
    queryFn: () => listRequirements(100, 0),
  });
  const requirements = reqData?.items ?? [];

  const extractMutation = useMutation({
    mutationFn: (reqId: string) =>
      extractFeatureNodes({ requirement_id: reqId }),
    onSuccess: (data) => {
      setErrorMsg(null);
      setSuccessMsg(null);
      setThreadId(data.thread_id);
      setProposedTree(data.proposed_tree ?? []);
      if (data.status === "error" || (data.proposed_tree ?? []).length === 0) {
        setErrorMsg(data.error ?? "Extraction produced no nodes.");
      }
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : "Extraction failed.");
      setThreadId(null);
      setProposedTree([]);
    },
  });

  const approveMutation = useMutation({
    mutationFn: () =>
      approveFeatureNodes({
        thread_id: threadId!,
        approver,
      }),
    onSuccess: (data) => {
      setSuccessMsg(
        `Approved ${data.committed_node_ids?.length ?? 0} feature node(s).`,
      );
      setThreadId(null);
      setProposedTree([]);
      qc.invalidateQueries({ queryKey: ["feature-nodes"] });
      onApproved?.();
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : "Approval failed.");
    },
  });

  const rejectMutation = useMutation({
    mutationFn: () =>
      rejectFeatureNodes({
        thread_id: threadId!,
        approver,
      }),
    onSuccess: () => {
      setSuccessMsg("Rejected. You can re-run extraction to propose a new tree.");
      setThreadId(null);
      setProposedTree([]);
      qc.invalidateQueries({ queryKey: ["feature-nodes"] });
      onRejected?.();
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : "Rejection failed.");
    },
  });

  function handleExtract(e: React.FormEvent) {
    e.preventDefault();
    if (!requirementId) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    extractMutation.mutate(requirementId);
  }

  function handleApprove() {
    if (!threadId) return;
    approveMutation.mutate();
  }

  function handleReject() {
    if (!threadId) return;
    rejectMutation.mutate();
  }

  return (
    <section className="flex flex-col gap-4 rounded-lg border border-neutral-800 bg-neutral-900/40 p-5">
      <div>
        <h2 className="text-lg font-semibold">Extract Feature Node Tree</h2>
        <p className="mt-1 text-sm text-neutral-500">
          Select an approved PRD and run LLM extraction (LlamaIndex + Ollama)
          to propose a Feature Node tree. The workflow pauses for human
          approval before committing nodes to Postgres.
        </p>
      </div>

      <form onSubmit={handleExtract} className="flex flex-col gap-3">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-neutral-400">PRD (Requirement)</span>
          <select
            value={requirementId}
            onChange={(e) => setRequirementId(e.target.value)}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 focus:border-orange-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            required
          >
            <option value="">Select a PRD…</option>
            {requirements.map((r) => (
              <option key={r.id} value={r.id}>
                {r.title} ({r.status})
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1 text-sm">
          <span className="text-neutral-400">Approver identity</span>
          <input
            type="text"
            value={approver}
            onChange={(e) => setApprover(e.target.value)}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 focus:border-orange-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            required
          />
        </label>

        <button
          type="submit"
          disabled={extractMutation.isPending || !requirementId}
          className="inline-flex h-10 w-fit items-center justify-center rounded-md bg-orange-500 px-5 text-sm font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950 disabled:opacity-60"
        >
          {extractMutation.isPending ? "Extracting…" : "Extract Feature Nodes"}
        </button>
      </form>

      {errorMsg && (
        <div className="rounded-md border border-red-900 bg-red-950/40 p-3 text-sm text-red-200">
          {errorMsg}
        </div>
      )}

      {successMsg && (
        <div className="rounded-md border border-green-900 bg-green-950/40 p-3 text-sm text-green-200">
          {successMsg}
        </div>
      )}

      {threadId && proposedTree.length > 0 && (
        <div className="flex flex-col gap-3 border-t border-neutral-800 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-neutral-300">
              Proposed Tree ({proposedTree.length} nodes)
            </h3>
            <span className="font-mono text-xs text-neutral-500">
              thread: {threadId.slice(0, 8)}…
            </span>
          </div>

          <ul className="flex flex-col gap-1.5">
            {proposedTree.map((spec) => (
              <li
                key={spec.temp_id}
                className="rounded border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-sm"
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${STATUS_STYLES.proposed}`}
                  >
                    proposed
                  </span>
                  <span className="font-medium text-neutral-100">
                    {spec.name}
                  </span>
                  {spec.parent_temp_id ? (
                    <span className="text-xs text-neutral-500">
                      ↳ parent: {spec.parent_temp_id}
                    </span>
                  ) : (
                    <span className="text-xs text-neutral-500">root</span>
                  )}
                </div>
                <p className="mt-1 text-xs text-neutral-400">
                  {spec.description}
                </p>
                {spec.architectural_notes ? (
                  <p className="mt-0.5 text-xs text-neutral-500">
                    Notes: {spec.architectural_notes}
                  </p>
                ) : null}
                {spec.dependencies && spec.dependencies.length > 0 ? (
                  <p className="mt-0.5 text-xs text-neutral-500">
                    Deps: {spec.dependencies.join(", ")}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={handleApprove}
              disabled={approveMutation.isPending}
              className="inline-flex h-9 items-center justify-center rounded-md bg-green-700 px-4 text-sm font-medium text-white transition-colors hover:bg-green-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-green-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950 disabled:opacity-60"
            >
              {approveMutation.isPending ? "Approving…" : "Approve Tree"}
            </button>
            <button
              type="button"
              onClick={handleReject}
              disabled={rejectMutation.isPending}
              className="inline-flex h-9 items-center justify-center rounded-md border border-red-800 px-4 text-sm font-medium text-red-300 transition-colors hover:bg-red-950/40 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950 disabled:opacity-60"
            >
              {rejectMutation.isPending ? "Rejecting…" : "Reject Tree"}
            </button>
          </div>
          <p className="text-xs text-neutral-500">
            Approving commits the nodes to Postgres with status=&quot;approved&quot;,
            approved_by, and approved_at. Rejecting allows re-generation without
            overwriting rejected nodes.
          </p>
        </div>
      )}
    </section>
  );
}

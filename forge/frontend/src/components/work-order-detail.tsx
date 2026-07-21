"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getFeatureNode, getWorkOrder } from "@/lib/api";
import { CommentList } from "./collab/comment-list";

const STATUS_STYLES: Record<string, string> = {
  pending: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  assigned: "bg-blue-900 text-blue-200",
  in_progress: "bg-indigo-900 text-indigo-200",
  review: "bg-amber-900 text-amber-200",
  done: "bg-emerald-900 text-emerald-200",
  failed: "bg-red-900 text-red-200",
};

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

/**Work Order detail view (VAL-WORKORDER-011). Shows the full Work Order:
 * implementation plan, files to touch, acceptance criteria, status, and
 * a link to the parent Feature Node (which in turn links back to the
 * originating PRD, satisfying VAL-WORKORDER-007).*/

export function WorkOrderDetail({ id }: { id: string }) {
  const {
    data: wo,
    isLoading,
    error,
  } = useQuery({
    queryKey: ["work-order", id],
    queryFn: () => getWorkOrder(id),
  });

  // Fetch the parent Feature Node so we can show its name as the label
  // for the parent Feature Node link (VAL-WORKORDER-011). Falls back to
  // the node id when the node cannot be loaded.
  const { data: featureNode } = useQuery({
    queryKey: ["feature-node", wo?.feature_node_id],
    queryFn: () => getFeatureNode(wo!.feature_node_id),
    enabled: !!wo?.feature_node_id,
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading work order…</p>;
  }
  if (error || !wo) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load work order. It may not exist.
      </div>
    );
  }

  const files = wo.files_to_touch ?? [];
  const criteria = wo.acceptance_criteria ?? [];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-1 flex flex-wrap items-center gap-3">
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium uppercase ${STATUS_STYLES[wo.status] ?? STATUS_STYLES.pending}`}
            >
              {wo.status}
            </span>
            <span className="text-xs text-neutral-500">
              Created {formatDate(wo.created_at)}
            </span>
          </div>
          <h1 className="text-2xl font-bold tracking-tight">{wo.title}</h1>
        </div>
        <Link
          href="/work-orders"
          className="inline-flex h-9 items-center justify-center rounded-md px-3 text-sm text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
        >
          ← Back to list
        </Link>
      </div>

      <section>
        <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Parent Feature Node
        </h2>
        <Link
          href={`/blueprints/${wo.feature_node_id}`}
          className="text-orange-300 hover:underline focus:outline-none focus-visible:underline"
        >
          {featureNode?.name ?? wo.feature_node_id}
        </Link>
      </section>

      <section>
        <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Implementation Plan
        </h2>
        <div className="whitespace-pre-wrap rounded-md border border-neutral-800 bg-neutral-900/60 p-5 text-sm text-neutral-200">
          {wo.implementation_plan}
        </div>
      </section>

      <section>
        <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Files to Touch
        </h2>
        {files.length === 0 ? (
          <p className="text-sm text-neutral-500">
            No files identified (greenfield or no indexed codebase).
          </p>
        ) : (
          <ul className="flex flex-col gap-1">
            {files.map((f) => (
              <li
                key={f}
                className="rounded border border-neutral-800 bg-neutral-900/60 px-3 py-1.5 font-mono text-xs text-neutral-300"
              >
                {f}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Acceptance Criteria
        </h2>
        {criteria.length === 0 ? (
          <p className="text-sm text-neutral-500">
            No acceptance criteria recorded.
          </p>
        ) : (
          <ol className="flex flex-col gap-1.5">
            {criteria.map((c, i) => (
              <li
                key={i}
                className="flex gap-2 rounded border border-neutral-800 bg-neutral-900/60 px-3 py-1.5 text-sm text-neutral-200"
              >
                <span className="font-mono text-xs text-neutral-500">
                  {i + 1}.
                </span>
                <span>{c}</span>
              </li>
            ))}
          </ol>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Work Order ID
        </h2>
        <p className="font-mono text-xs text-neutral-400">{wo.id}</p>
      </section>

      <CommentList
        entityType="work_order"
        entityId={wo.id}
        title="Comments on this Work Order"
      />
    </div>
  );
}

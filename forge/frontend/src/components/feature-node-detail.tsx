"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getFeatureNode, listAuditEvents } from "@/lib/api";
import type { AuditEvent, FeatureNode } from "@/lib/types";
import { CommentList } from "./collab/comment-list";
import { CollaborativeArchitecturalNotes } from "./collab/collaborative-feature-node";

const STATUS_LABEL: Record<string, string> = {
  proposed: "Proposed",
  approved: "Approved",
  in_progress: "In Progress",
  done: "Done",
  rejected: "Rejected",
};

const STATUS_STYLES: Record<string, string> = {
  proposed: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  in_progress: "bg-blue-900 text-blue-200",
  done: "bg-emerald-900 text-emerald-200",
  rejected: "bg-red-900 text-red-200",
};

function formatDate(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

interface AuditListProps {
  nodeId: string;
}

/**Audit events for a single feature node (VAL-BLUEPRINT-017). Shown in
 * the detail view so reviewers can see approval/rejection history.*/
function AuditList({ nodeId }: AuditListProps) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["audit", "feature_node", nodeId],
    queryFn: () =>
      listAuditEvents({
        entityType: "feature_node",
        entityId: nodeId,
        limit: 20,
      }),
  });

  if (isLoading) {
    return <p className="text-xs text-neutral-500">Loading audit events…</p>;
  }
  if (error) {
    return (
      <p className="text-xs text-red-300">Failed to load audit events.</p>
    );
  }
  const events: AuditEvent[] = data ?? [];
  if (events.length === 0) {
    return (
      <p className="text-xs text-neutral-500">
        No audit events recorded for this node.
      </p>
    );
  }
  return (
    <ul className="flex flex-col gap-1.5">
      {events.map((ev) => (
        <li
          key={ev.id}
          className="rounded border border-neutral-800 bg-neutral-900/60 px-3 py-1.5 text-xs"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-neutral-200">{ev.action}</span>
            <span className="text-neutral-500">by {ev.actor}</span>
            <span className="text-neutral-600">{formatDate(ev.created_at)}</span>
          </div>
          {ev.metadata ? (
            <pre className="mt-1 overflow-x-auto text-[10px] text-neutral-500">
              {JSON.stringify(ev.metadata, null, 2)}
            </pre>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

interface FeatureNodeDetailProps {
  /**Either an id (fetch from API) or a preloaded node object.*/
  id?: string;
  node?: FeatureNode;
}

/**Feature Node detail view showing all stored fields (VAL-BLUEPRINT-010):
 * name, description, architectural_notes, dependencies, status, parent
 * PRD link, and approval metadata (approved_by, approved_at). Also shows
 * audit events for approval and rejection (VAL-BLUEPRINT-017).*/

export function FeatureNodeDetail({ id, node: preloaded }: FeatureNodeDetailProps) {
  const nodeId = id ?? preloaded?.id;

  // Only fetch when we have an id and no preloaded node.
  const { data, isLoading, error } = useQuery({
    queryKey: ["feature-node", nodeId],
    queryFn: () => getFeatureNode(nodeId!),
    enabled: !!nodeId && !preloaded,
  });

  const node = preloaded ?? data;
  if (!nodeId) {
    return (
      <p className="text-sm text-neutral-500">
        Select a node in the tree to view its details.
      </p>
    );
  }
  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading feature node…</p>;
  }
  if (error || !node) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load feature node. It may not exist.
      </div>
    );
  }

  const deps = node.dependencies ?? [];

  return (
    <div className="flex flex-col gap-5">
      <div>
        <div className="mb-1 flex flex-wrap items-center gap-3">
          <span
            className={`rounded px-2 py-0.5 text-xs font-medium uppercase ${STATUS_STYLES[node.status] ?? STATUS_STYLES.proposed}`}
          >
            {STATUS_LABEL[node.status] ?? node.status}
          </span>
          <span className="text-xs text-neutral-500">
            Created {formatDate(node.created_at)}
          </span>
        </div>
        <h2 className="text-xl font-bold tracking-tight">{node.name}</h2>
      </div>

      <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Description
          </dt>
          <dd className="mt-1 text-sm text-neutral-200">{node.description}</dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Architectural Notes
          </dt>
          <dd className="mt-1">
            <CollaborativeArchitecturalNotes
              nodeId={node.id}
              initialNotes={node.architectural_notes ?? ""}
            />
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Dependencies
          </dt>
          <dd className="mt-1 text-sm text-neutral-300">
            {deps.length === 0 ? (
              <span className="text-neutral-500">None</span>
            ) : (
              <ul className="flex flex-col gap-1">
                {deps.map((depId) => (
                  <li key={depId}>
                    <Link
                      href={`/blueprints/${depId}`}
                      className="text-orange-300 hover:underline focus:outline-none focus-visible:underline"
                    >
                      {depId}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Parent PRD
          </dt>
          <dd className="mt-1 text-sm">
            <Link
              href={`/requirements/${node.requirement_id}`}
              className="text-orange-300 hover:underline focus:outline-none focus-visible:underline"
            >
              {node.requirement_id}
            </Link>
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Approved By
          </dt>
          <dd className="mt-1 text-sm text-neutral-200">
            {node.approved_by ?? "—"}
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Approved At
          </dt>
          <dd className="mt-1 text-sm text-neutral-200">
            {formatDate(node.approved_at)}
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Parent Node
          </dt>
          <dd className="mt-1 text-sm">
            {node.parent_id ? (
              <Link
                href={`/blueprints/${node.parent_id}`}
                className="text-orange-300 hover:underline focus:outline-none focus-visible:underline"
              >
                {node.parent_id}
              </Link>
            ) : (
              <span className="text-neutral-500">Root</span>
            )}
          </dd>
        </div>

        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            Node ID
          </dt>
          <dd className="mt-1 font-mono text-xs text-neutral-400">{node.id}</dd>
        </div>
      </dl>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-neutral-300">
          Audit Events
        </h3>
        <AuditList nodeId={node.id} />
      </section>

      <CommentList
        entityType="feature_node"
        entityId={node.id}
        title="Comments on this Feature Node"
      />

      <div>
        <Link
          href="/blueprints"
          className="text-sm text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:underline"
        >
          ← Back to tree
        </Link>
      </div>
    </div>
  );
}

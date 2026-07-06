"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { listFeatureNodes, listWorkOrders } from "@/lib/api";
import type { FeatureNodeListItem, WorkOrderStatus } from "@/lib/types";

const STATUS_STYLES: Record<WorkOrderStatus, string> = {
  pending: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  assigned: "bg-blue-900 text-blue-200",
  in_progress: "bg-indigo-900 text-indigo-200",
  review: "bg-amber-900 text-amber-200",
  done: "bg-emerald-900 text-emerald-200",
  failed: "bg-red-900 text-red-200",
};

const FILTER_OPTIONS: { value: string; label: string }[] = [
  { value: "all", label: "All statuses" },
  { value: "pending", label: "Pending" },
  { value: "approved", label: "Approved" },
  { value: "assigned", label: "Assigned" },
  { value: "in_progress", label: "In Progress" },
  { value: "review", label: "Review" },
  { value: "done", label: "Done" },
  { value: "failed", label: "Failed" },
];

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

/**Work Order list view (VAL-WORKORDER-012). Shows all Work Orders with
 * title, status, and parent Feature Node reference. Each item links to
 * its detail view. Filterable by status (VAL-WORKORDER-022).
 *
 * The parent Feature Node reference is rendered as a link to the
 * blueprint detail page. Feature Node names are fetched once and used as
 * the link label, falling back to the node id when the name is
 * unavailable (e.g. a node that has been rejected or is missing).*/

export function WorkOrderList() {
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const {
    data: workOrders,
    isLoading,
    error,
  } = useQuery({
    queryKey: ["work-orders", statusFilter],
    queryFn: () =>
      listWorkOrders(statusFilter === "all" ? {} : { status: statusFilter }),
  });

  // Fetch all feature nodes once to build a name lookup for the parent
  // Feature Node reference. This is a single request that powers the
  // label for every list row.
  const { data: featureNodes } = useQuery({
    queryKey: ["feature-nodes"],
    queryFn: () => listFeatureNodes(),
  });

  const nodeNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of (featureNodes as FeatureNodeListItem[] | undefined) ?? []) {
      map.set(n.id, n.name);
    }
    return map;
  }, [featureNodes]);

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading work orders…</p>;
  }
  if (error) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load work orders.
      </div>
    );
  }

  const items = workOrders ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-neutral-500">
          {items.length} Work Order{items.length === 1 ? "" : "s"}
        </p>
        <label className="flex items-center gap-2 text-sm text-neutral-400">
          <span className="sr-only">Filter by status</span>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-sm text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            {FILTER_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {items.length === 0 ? (
        <div className="flex flex-col items-center gap-4 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl">
            🛠️
          </div>
          <div>
            <h2 className="text-lg font-semibold">No Work Orders found</h2>
            <p className="mt-1 text-sm text-neutral-500">
              {statusFilter === "all"
                ? "Generate a Work Order from an approved Feature Node to get started."
                : `No Work Orders with status "${statusFilter}". Try a different filter.`}
            </p>
          </div>
        </div>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((wo) => {
            const parentName = nodeNameById.get(wo.feature_node_id);
            return (
              <li
                key={wo.id}
                className="flex flex-wrap items-center gap-3 rounded-md border border-neutral-800 bg-neutral-900 px-4 py-3 transition-colors hover:border-neutral-700"
              >
                <Link
                  href={`/work-orders/${wo.id}`}
                  className="flex-1 font-medium text-neutral-100 hover:text-orange-300 focus:outline-none focus-visible:underline"
                >
                  {wo.title}
                </Link>
                <span
                  className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLES[wo.status] ?? STATUS_STYLES.pending}`}
                >
                  {wo.status}
                </span>
                <Link
                  href={`/blueprints/${wo.feature_node_id}`}
                  className="text-xs text-orange-300 hover:underline focus:outline-none focus-visible:underline"
                  title={`Feature Node ${wo.feature_node_id}`}
                >
                  {parentName ?? wo.feature_node_id.slice(0, 8)}
                </Link>
                <span className="text-xs text-neutral-600">
                  {formatDate(wo.created_at)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

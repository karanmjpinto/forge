"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { listAgentRuns, listWorkOrders } from "@/lib/api";
import type { AgentRunListItem, AgentRunStatus, WorkOrderListItem } from "@/lib/types";

const STATUS_STYLES: Record<AgentRunStatus, string> = {
  pending: "bg-neutral-700 text-neutral-200",
  running: "bg-indigo-900 text-indigo-200 animate-pulse",
  success: "bg-emerald-900 text-emerald-200",
  failed: "bg-red-900 text-red-200",
  blocked: "bg-amber-900 text-amber-200",
};

function formatTime(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

/**Agent Run list view (VAL-EXEC-012). Shows all Agent Runs with status,
 * Work Order reference, gitleaks status, and timestamps. Each item links
 * to the detail view. Filterable by status.
 *
 * Real-time polling: uses TanStack Query with a 3-second refetch interval
 * (well under the 5-second lag requirement) so that running agent runs
 * update without manual page refresh. The polling is always on to catch
 * newly created runs as well.
 */
export function AgentRunList() {
  const { data: runs, isLoading, error } = useQuery({
    queryKey: ["agent-runs"],
    queryFn: () => listAgentRuns(),
    refetchInterval: 3000, // <5s lag requirement (VAL-EXEC-012)
  });

  // Fetch work orders once to build a title lookup for the Work Order reference
  const { data: workOrders } = useQuery({
    queryKey: ["work-orders"],
    queryFn: () => listWorkOrders(),
  });

  const woTitleById = new Map<string, string>();
  for (const wo of (workOrders as WorkOrderListItem[] | undefined) ?? []) {
    woTitleById.set(wo.id, wo.title);
  }

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading agent runs…</p>;
  }
  if (error) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load agent runs.
      </div>
    );
  }

  const items = (runs as AgentRunListItem[] | undefined) ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-neutral-500">
          {items.length} Agent Run{items.length === 1 ? "" : "s"}
          <span className="ml-2 text-xs text-neutral-600">
            (auto-refreshing every 3s)
          </span>
        </p>
      </div>

      {items.length === 0 ? (
        <div className="flex flex-col items-center gap-4 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl">
            🤖
          </div>
          <div>
            <h2 className="text-lg font-semibold">No Agent Runs yet</h2>
            <p className="mt-1 text-sm text-neutral-500">
              Execute a Work Order to start an agent run. The LangGraph
              pipeline (gitleaks → orchestrator → workers → reviewer) will
              appear here in real-time.
            </p>
          </div>
          <Link
            href="/work-orders"
            className="inline-flex h-9 items-center justify-center rounded-md border border-neutral-700 px-4 text-sm text-neutral-200 transition-colors hover:border-neutral-600 hover:bg-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            Browse Work Orders →
          </Link>
        </div>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((run) => {
            const woTitle = woTitleById.get(run.work_order_id);
            return (
              <li
                key={run.id}
                className="flex flex-wrap items-center gap-3 rounded-md border border-neutral-800 bg-neutral-900 px-4 py-3 transition-colors hover:border-neutral-700"
              >
                <Link
                  href={`/agents/${run.id}`}
                  className="flex-1 font-medium text-neutral-100 hover:text-orange-300 focus:outline-none focus-visible:underline"
                >
                  {woTitle ?? `Agent Run ${run.id.slice(0, 8)}`}
                </Link>
                <span
                  className={`rounded px-2 py-0.5 text-xs font-medium uppercase ${STATUS_STYLES[run.status] ?? STATUS_STYLES.pending}`}
                >
                  {run.status}
                </span>
                {run.gitleaks_status && (
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-medium ${
                      run.gitleaks_status === "pass"
                        ? "bg-green-900 text-green-200"
                        : run.gitleaks_status === "fail"
                          ? "bg-red-900 text-red-200"
                          : "bg-neutral-700 text-neutral-300"
                    }`}
                    title={`Gitleaks: ${run.gitleaks_status}`}
                  >
                    gitleaks: {run.gitleaks_status}
                  </span>
                )}
                <Link
                  href={`/work-orders/${run.work_order_id}`}
                  className="text-xs text-orange-300 hover:underline focus:outline-none focus-visible:underline"
                  title={`Work Order ${run.work_order_id}`}
                >
                  {woTitle ?? run.work_order_id.slice(0, 8)}
                </Link>
                <span className="text-xs text-neutral-600">
                  {formatTime(run.started_at)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

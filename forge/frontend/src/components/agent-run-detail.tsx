"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getAgentRun, getWorkOrder, listAuditEvents } from "@/lib/api";
import type { AgentRun, AuditEvent } from "@/lib/types";
import { DiffViewer } from "./diff-viewer";
import { CostTracker } from "./cost-tracker";
import { GraphNodeStatus } from "./graph-node-status";
import { AuditTrail } from "./audit-trail";

const STATUS_STYLES: Record<string, string> = {
  pending: "bg-neutral-700 text-neutral-200",
  running: "bg-indigo-900 text-indigo-200",
  success: "bg-emerald-900 text-emerald-200",
  failed: "bg-red-900 text-red-200",
  blocked: "bg-amber-900 text-amber-200",
};

function formatTimestamp(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

/**Is this agent run in a non-terminal state (needs real-time polling)?*/
function isActive(status: string): boolean {
  return status === "pending" || status === "running";
}

/**Agent Run detail view (VAL-EXEC-012/013/014/015).
 *
 * Combines:
 * - Real-time status with graph node display (polling <5s for active runs)
 * - Cost tracking (tokens, cost, duration) from audit events + agent_run
 * - Diff/PR output with syntax highlighting
 * - Audit trail timeline showing every agent decision, file touched, and cost
 *
 * The page polls the agent run and audit events every 3 seconds while the
 * run is active (pending/running), and stops polling once a terminal state
 * (success/failed/blocked) is reached. This satisfies the <5s lag
 * requirement (VAL-EXEC-012).
 */
export function AgentRunDetail({ id }: { id: string }) {
  // Fetch the agent run with real-time polling for active runs
  const {
    data: run,
    isLoading,
    error,
  } = useQuery<AgentRun>({
    queryKey: ["agent-run", id],
    queryFn: () => getAgentRun(id),
    refetchInterval: (query) => {
      const data = query.state.data as AgentRun | undefined;
      return data && isActive(data.status) ? 3000 : false;
    },
  });

  // Fetch audit events for this agent run, also polling while active
  const { data: auditEvents } = useQuery<AuditEvent[]>({
    queryKey: ["audit-events", "agent_run", id],
    queryFn: () =>
      listAuditEvents({ entityType: "agent_run", entityId: id, limit: 100 }),
    refetchInterval: () => {
      return run && isActive(run.status) ? 3000 : false;
    },
    enabled: !!run,
  });

  // Fetch the parent Work Order for context
  const { data: workOrder } = useQuery({
    queryKey: ["work-order", run?.work_order_id],
    queryFn: () => getWorkOrder(run!.work_order_id),
    enabled: !!run?.work_order_id,
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading agent run…</p>;
  }
  if (error || !run) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load agent run. It may not exist.
      </div>
    );
  }

  const events = (auditEvents as AuditEvent[] | undefined) ?? [];
  const isActiveRun = isActive(run.status);

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-1 flex flex-wrap items-center gap-3">
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium uppercase ${STATUS_STYLES[run.status] ?? STATUS_STYLES.pending}`}
            >
              {run.status}
            </span>
            {isActiveRun && (
              <span className="flex items-center gap-1.5 text-xs text-indigo-300">
                <span className="h-2 w-2 animate-pulse rounded-full bg-indigo-400" />
                Live
              </span>
            )}
          </div>
          <h1 className="text-2xl font-bold tracking-tight">
            {workOrder?.title ?? `Agent Run ${run.id.slice(0, 8)}`}
          </h1>
          <div className="mt-1 flex flex-wrap gap-3 text-xs text-neutral-500">
            <span>
              Started: {formatTimestamp(run.started_at)}
            </span>
            <span>
              Completed: {formatTimestamp(run.completed_at)}
            </span>
          </div>
        </div>
        <Link
          href="/agents"
          className="inline-flex h-9 items-center justify-center rounded-md px-3 text-sm text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
        >
          ← Back to list
        </Link>
      </div>

      {/* Current Graph Node (VAL-EXEC-012) */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Execution Pipeline
        </h2>
        <GraphNodeStatus
          status={run.status}
          gitleaksStatus={run.gitleaks_status}
          auditEvents={events}
        />
      </section>

      {/* Cost Tracking (VAL-EXEC-013) */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Cost Tracking
        </h2>
        <CostTracker
          cost={run.cost}
          durationSeconds={run.duration_seconds}
          startedAt={run.started_at}
          completedAt={run.completed_at}
          status={run.status}
          auditEvents={events}
        />
      </section>

      {/* Model Routing */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Model Routing
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <ModelCard role="Orchestrator" model={run.orchestrator_model} />
          <ModelCard role="Worker" model={run.worker_model} />
          <ModelCard role="Reviewer" model={run.reviewer_model} />
        </div>
      </section>

      {/* Gitleaks + Temporal info */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Execution Details
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <DetailRow
            label="Gitleaks Pre-flight"
            value={run.gitleaks_status ?? "not run"}
            highlight={run.gitleaks_status === "fail"}
          />
          <DetailRow
            label="Temporal Workflow ID"
            value={run.temporal_workflow_id ?? "—"}
            mono
          />
          <DetailRow
            label="Work Order"
            value={workOrder?.title ?? run.work_order_id}
            link={`/work-orders/${run.work_order_id}`}
          />
          <DetailRow label="Run ID" value={run.id} mono />
        </div>
      </section>

      {/* Diff / PR Output (VAL-EXEC-014) */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Diff / PR Output
        </h2>
        {run.status === "success" && run.diff ? (
          <DiffViewer diff={run.diff} />
        ) : run.status === "blocked" ? (
          <div className="rounded-lg border border-amber-800 bg-amber-950/30 p-6 text-center">
            <p className="text-sm text-amber-200">
              Execution was blocked by Gitleaks pre-flight. No diff produced.
            </p>
            <p className="mt-1 text-xs text-amber-400/70">
              A security Work Order has been filed to remediate detected secrets.
            </p>
          </div>
        ) : run.status === "failed" ? (
          <div className="rounded-lg border border-red-800 bg-red-950/30 p-6 text-center">
            <p className="text-sm text-red-200">
              Agent run failed. No diff produced.
            </p>
          </div>
        ) : isActiveRun ? (
          <div className="rounded-lg border border-dashed border-neutral-700 bg-neutral-900/50 p-6 text-center">
            <p className="text-sm text-neutral-400">
              <span className="inline-block h-3 w-3 animate-pulse rounded-full bg-indigo-400 align-middle mr-2" />
              Agent run in progress. Diff will appear here when the run completes.
            </p>
          </div>
        ) : run.diff ? (
          <DiffViewer diff={run.diff} />
        ) : (
          <p className="text-sm text-neutral-500">No diff produced.</p>
        )}
      </section>

      {/* Audit Trail (VAL-EXEC-015) */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Audit Trail
          <span className="ml-2 font-normal text-neutral-600">
            ({events.length} event{events.length === 1 ? "" : "s"})
          </span>
        </h2>
        <AuditTrail events={events} />
      </section>
    </div>
  );
}

function ModelCard({ role, model }: { role: string; model: string }) {
  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 px-4 py-3">
      <p className="text-xs font-medium uppercase tracking-wide text-neutral-500">
        {role}
      </p>
      <p className="mt-1 font-mono text-sm text-neutral-200">{model}</p>
    </div>
  );
}

function DetailRow({
  label,
  value,
  mono,
  highlight,
  link,
}: {
  label: string;
  value: string;
  mono?: boolean;
  highlight?: boolean;
  link?: string;
}) {
  return (
    <div className="flex items-center justify-between rounded-md border border-neutral-800 bg-neutral-900 px-4 py-2.5">
      <span className="text-xs font-medium uppercase tracking-wide text-neutral-500">
        {label}
      </span>
      {link ? (
        <Link
          href={link}
          className={`text-sm text-orange-300 hover:underline focus:outline-none focus-visible:underline ${mono ? "font-mono" : ""}`}
        >
          {value}
        </Link>
      ) : (
        <span
          className={[
            "text-sm",
            highlight ? "text-red-300" : "text-neutral-200",
            mono ? "font-mono" : "",
          ].join(" ")}
        >
          {value}
        </span>
      )}
    </div>
  );
}

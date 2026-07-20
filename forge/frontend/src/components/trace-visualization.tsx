"use client";

/**Trace visualization for the audit dashboard (VAL-GOV-011).

Renders a visual trace graph showing the lineage from a selected
Requirement (PRD) down to its FeatureNodes → WorkOrders → AgentRuns →
ValidationResults, connected by edges. Each node is clickable and shows
details (status, actor, timestamp). The graph is rendered as a layered
timeline tree (vertical layers per entity type, horizontal siblings
within a layer) using plain Tailwind — no external graph library, to
keep the bundle small.

Backed by GET /api/trace/from-requirement/{id} (VAL-GOV-002) and
GET /api/trace/from-agent-run/{id} (VAL-GOV-001).
*/

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import Link from "next/link";
import { getTraceFromRequirement, listRequirements } from "@/lib/api";
import type {
  AgentRunTraceOut,
  RequirementListItem,
  ValidationResultTraceOut,
  WorkOrderTraceOut,
} from "@/lib/types";
import { ApiClientError } from "@/lib/api";
import { formatTimestamp } from "@/lib/validation";

/**Status badge classes shared across entity types in the trace tree.*/
function statusBadgeClass(status: string): string {
  const s = status.toLowerCase();
  if (
    s === "approved" ||
    s === "success" ||
    s === "pass" ||
    s === "done" ||
    s === "merged"
  )
    return "bg-emerald-900 text-emerald-200 border border-emerald-700";
  if (
    s === "fail" ||
    s === "failed" ||
    s === "blocked" ||
    s === "rejected"
  )
    return "bg-red-900 text-red-200 border border-red-700";
  if (s === "running" || s === "in_progress" || s === "review")
    return "bg-blue-900 text-blue-200 border border-blue-700";
  if (s === "pending" || s === "proposed" || s === "assigned")
    return "bg-yellow-900 text-yellow-200 border border-yellow-700";
  return "bg-neutral-800 text-neutral-400 border border-neutral-700";
}

function NodeCard({
  label,
  title,
  status,
  timestamp,
  href,
  meta,
}: {
  label: string;
  title: string;
  status?: string;
  timestamp?: string | null;
  href?: string;
  meta?: React.ReactNode;
}) {
  const inner = (
    <>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-orange-300">
          {label}
        </span>
        {status ? (
          <span
            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${statusBadgeClass(status)}`}
          >
            {status}
          </span>
        ) : null}
      </div>
      <div className="mt-1 text-sm font-medium text-neutral-100">
        {title}
      </div>
      {meta ? <div className="mt-1 text-xs text-neutral-400">{meta}</div> : null}
      {timestamp ? (
        <div className="mt-1 text-[10px] text-neutral-600">
          {formatTimestamp(timestamp)}
        </div>
      ) : null}
    </>
  );

  return (
    <div className="w-full rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2 transition-colors hover:border-orange-500/50">
      {href ? (
        <Link href={href} className="block focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 rounded-md">
          {inner}
        </Link>
      ) : (
        inner
      )}
    </div>
  );
}

/**Vertical connector line between layers.*/
function LayerConnector() {
  return (
    <div className="flex justify-center" aria-hidden>
      <span className="h-4 w-px bg-neutral-700" />
    </div>
  );
}

function TraceTree({
  trace,
}: {
  trace: import("@/lib/types").TraceResponse;
}) {
  // Group work orders by feature node, agent runs by work order, validation
  // results by agent run — preserves the parent-child edges of the graph.
  const workOrdersByFn = useMemo(() => {
    const m = new Map<string, WorkOrderTraceOut[]>();
    for (const wo of trace.work_orders) {
      const arr = m.get(wo.feature_node_id) ?? [];
      arr.push(wo);
      m.set(wo.feature_node_id, arr);
    }
    return m;
  }, [trace.work_orders]);

  const agentRunsByWo = useMemo(() => {
    const m = new Map<string, AgentRunTraceOut[]>();
    for (const ar of trace.agent_runs) {
      const arr = m.get(ar.work_order_id) ?? [];
      arr.push(ar);
      m.set(ar.work_order_id, arr);
    }
    return m;
  }, [trace.agent_runs]);

  const validationByAr = useMemo(() => {
    const m = new Map<string, ValidationResultTraceOut[]>();
    for (const vr of trace.validation_results) {
      const arr = m.get(vr.agent_run_id) ?? [];
      arr.push(vr);
      m.set(vr.agent_run_id, arr);
    }
    return m;
  }, [trace.validation_results]);

  return (
    <div className="flex flex-col gap-2">
      {/* Layer 1 — Requirement */}
      <NodeCard
        label="Requirement (PRD)"
        title={trace.requirement.title}
        status={trace.requirement.status}
        timestamp={trace.requirement.created_at}
        href={`/requirements/${trace.requirement.id}`}
        meta={
          <span>
            v{trace.requirement.version} · by {trace.requirement.author}
          </span>
        }
      />

      {trace.feature_nodes.length === 0 &&
      trace.work_orders.length === 0 ? (
        <>
          <LayerConnector />
          <p className="rounded-md border border-dashed border-neutral-800 bg-neutral-900/50 px-3 py-4 text-center text-xs text-neutral-500">
            No downstream Feature Nodes, Work Orders, Agent Runs, or
            Validation Results yet for this requirement.
          </p>
        </>
      ) : (
        trace.feature_nodes.map((fn) => (
          <div key={fn.id} className="flex flex-col gap-2">
            <LayerConnector />
            {/* Layer 2 — Feature Node */}
            <NodeCard
              label="Feature Node"
              title={fn.name}
              status={fn.status}
              timestamp={fn.approved_at ?? fn.created_at}
              href={`/blueprints/${fn.id}`}
              meta={
                fn.approved_by ? (
                  <span>approved by {fn.approved_by}</span>
                ) : null
              }
            />
            {(workOrdersByFn.get(fn.id) ?? []).map((wo) => (
              <div key={wo.id} className="flex flex-col gap-2">
                <LayerConnector />
                {/* Layer 3 — Work Order */}
                <NodeCard
                  label="Work Order"
                  title={wo.title}
                  status={wo.status}
                  timestamp={wo.created_at}
                  href={`/work-orders/${wo.id}`}
                />
                {(agentRunsByWo.get(wo.id) ?? []).map((ar) => (
                  <div key={ar.id} className="flex flex-col gap-2">
                    <LayerConnector />
                    {/* Layer 4 — Agent Run */}
                    <NodeCard
                      label="Agent Run"
                      title={`Run ${ar.id.slice(0, 8)}`}
                      status={ar.status}
                      timestamp={ar.started_at ?? ar.completed_at}
                      href={`/agents/${ar.id}`}
                      meta={
                        <span className="flex flex-wrap gap-2">
                          {ar.gitleaks_status ? (
                            <span>
                              gitleaks: {ar.gitleaks_status}
                            </span>
                          ) : null}
                          {ar.cost != null ? (
                            <span>cost: {ar.cost}</span>
                          ) : null}
                          {ar.duration_seconds != null ? (
                            <span>{ar.duration_seconds}s</span>
                          ) : null}
                          {ar.commit_hash ? (
                            <span className="font-mono">
                              commit: {ar.commit_hash.slice(0, 7)}
                            </span>
                          ) : null}
                        </span>
                      }
                    />
                    {(validationByAr.get(ar.id) ?? []).map((vr) => (
                      <div key={vr.id} className="flex flex-col gap-2">
                        <LayerConnector />
                        {/* Layer 5 — Validation Result */}
                        <NodeCard
                          label="Validation Result"
                          title={`Validation ${vr.id.slice(0, 8)}`}
                          status={vr.status}
                          timestamp={vr.created_at}
                          href={`/validation/${vr.id}`}
                          meta={
                            vr.follow_up_work_order_id ? (
                              <span>
                                follow-up Work Order created
                              </span>
                            ) : (
                              <span>no follow-up</span>
                            )
                          }
                        />
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            ))}
          </div>
        ))
      )}
    </div>
  );
}

/**Select a requirement from a dropdown and render its trace tree.*/
export function TraceVisualization() {
  const [selectedId, setSelectedId] = useState<string>("");

  const requirementsQuery = useQuery<RequirementListItem[]>({
    queryKey: ["audit-trace-requirements"],
    queryFn: async () => (await listRequirements(100, 0)).items,
  });

  const traceQuery = useQuery({
    queryKey: ["audit-trace", selectedId],
    queryFn: () => getTraceFromRequirement(selectedId),
    enabled: !!selectedId,
  });

  const sortedRequirements = useMemo(
    () =>
      [...(requirementsQuery.data ?? [])].sort((a, b) =>
        a.title.localeCompare(b.title),
      ),
    [requirementsQuery.data],
  );

  return (
    <section
      aria-label="Trace visualization"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-neutral-400">
          <span className="font-medium uppercase tracking-wide">
            Requirement (PRD)
          </span>
          <select
            aria-label="Select a requirement to trace"
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="min-w-[16rem] rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            <option value="">— Select a requirement —</option>
            {sortedRequirements.map((r) => (
              <option key={r.id} value={r.id}>
                {r.title} ({r.status})
              </option>
            ))}
          </select>
        </label>
        {selectedId ? (
          <a
            href={`${process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:3100"}/api/trace/from-requirement/${selectedId}`}
            target="_blank"
            rel="noreferrer"
            className="rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-xs text-neutral-300 hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            View raw JSON ↗
          </a>
        ) : null}
      </div>

      <div className="mt-4">
        {requirementsQuery.isLoading ? (
          <p className="text-sm text-neutral-500">Loading requirements…</p>
        ) : requirementsQuery.error ? (
          <p className="text-sm text-red-300">
            Failed to load requirements:{" "}
            {requirementsQuery.error instanceof ApiClientError
              ? requirementsQuery.error.message
              : "unknown error"}
          </p>
        ) : !selectedId ? (
          <p className="rounded-md border border-dashed border-neutral-800 bg-neutral-900/50 px-4 py-8 text-center text-sm text-neutral-500">
            Select a requirement above to render its trace graph
            (Requirement → Feature Node → Work Order → Agent Run →
            Validation Result).
          </p>
        ) : traceQuery.isLoading ? (
          <p className="text-sm text-neutral-500">Loading trace…</p>
        ) : traceQuery.error ? (
          <p className="text-sm text-red-300">
            Failed to load trace:{" "}
            {traceQuery.error instanceof ApiClientError
              ? traceQuery.error.message
              : "unknown error"}
          </p>
        ) : traceQuery.data ? (
          <TraceTree trace={traceQuery.data} />
        ) : null}
      </div>
    </section>
  );
}

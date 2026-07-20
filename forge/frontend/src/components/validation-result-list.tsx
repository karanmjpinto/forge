"use client";

/**Validation results dashboard (VAL-VALIDATE-022).
 *
 * Lists recent Validation Results with: agent run ID, feature node name,
 * overall status, test pass rate, SAST finding count, QA pass rate, and
 * timestamp. Filterable by status (pass/fail) and sortable by date
 * (newest/oldest first).
 *
 * Aggregation: each row fetches the parent Agent Run + Work Order +
 * Feature Node to display human-readable context. To avoid N+1 queries,
 * the parent entities are fetched once as bulk lists and looked up
 * in-memory. Per-row aggregation numbers (test pass rate, SAST count,
 * QA pass rate) come from the full Validation Result detail endpoint —
 * the list endpoint only returns id/agent_run_id/status/created_at, so
 * we hydrate each row with the detail to compute the aggregates.
 */

import { useMemo, useState } from "react";
import Link from "next/link";
import { useQueries, useQuery } from "@tanstack/react-query";
import {
  listAgentRuns,
  listFeatureNodes,
  listValidationResults,
  listWorkOrders,
  getValidationResult,
} from "@/lib/api";
import type {
  AgentRunListItem,
  FeatureNodeListItem,
  ValidationResult,
  ValidationResultListItem,
  WorkOrderListItem,
} from "@/lib/types";
import {
  extractQaScenarios,
  extractSastFindings,
  extractTestFailures,
  normalisePhase,
  readQaTotals,
  readSastTotals,
  readTestTotals,
} from "@/lib/validation";
import { OverallStatusBadge } from "./validation-status-badge";

type StatusFilter = "all" | "pass" | "fail";
type SortOrder = "newest" | "oldest";

const STATUS_FILTER_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "All statuses" },
  { value: "pass", label: "Passed" },
  { value: "fail", label: "Failed" },
];

const SORT_OPTIONS: { value: SortOrder; label: string }[] = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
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

interface Aggregates {
  testTotal?: number;
  testPassed?: number;
  testFailed?: number;
  sastCount?: number;
  qaTotal?: number;
  qaPassed?: number;
  qaFailed?: number;
}

function computeAggregates(vr: ValidationResult | undefined): Aggregates {
  if (!vr) return {};
  const testTotals = readTestTotals(vr.test_results);
  const sastTotals = readSastTotals(vr.sast_results);
  const qaTotals = readQaTotals(vr.qa_findings);
  // Fallbacks: derive counts from arrays when totals are absent
  const testFailures = extractTestFailures(vr.test_results).length;
  const sastFindings = extractSastFindings(vr.sast_results).length;
  const qaScenarios = extractQaScenarios(vr.qa_findings).length;
  return {
    testTotal: testTotals.total ?? (testTotals.passed ?? 0) + (testTotals.failed ?? testFailures),
    testPassed: testTotals.passed,
    testFailed: testTotals.failed ?? testFailures,
    sastCount: sastTotals.totalFindings ?? sastFindings,
    qaTotal: qaTotals.total ?? qaScenarios,
    qaPassed: qaTotals.passed,
    qaFailed: qaTotals.failed,
  };
}

export function ValidationResultList() {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");

  // Fetch the list of validation results (filtered by status at the API)
  const {
    data: list,
    isLoading,
    error,
  } = useQuery<ValidationResultListItem[]>({
    queryKey: ["validation-results", statusFilter],
    queryFn: () =>
      listValidationResults(
        statusFilter === "all" ? {} : { status: statusFilter },
      ),
  });

  // Bulk-fetch parent Agent Runs + Work Orders + Feature Nodes for context
  const { data: agentRuns } = useQuery<AgentRunListItem[]>({
    queryKey: ["agent-runs"],
    queryFn: () => listAgentRuns(),
  });
  const { data: workOrders } = useQuery<WorkOrderListItem[]>({
    queryKey: ["work-orders"],
    queryFn: () => listWorkOrders(),
  });
  const { data: featureNodes } = useQuery<FeatureNodeListItem[]>({
    queryKey: ["feature-nodes"],
    queryFn: () => listFeatureNodes(),
  });

  // Hydrate each row with the full Validation Result detail to compute
  // aggregate numbers (test pass rate, SAST count, QA pass rate). The
  // list endpoint only returns id/agent_run_id/status/created_at.
  const items = useMemo(
    () => (list as ValidationResultListItem[] | undefined) ?? [],
    [list],
  );
  const detailQueries = useQueries({
    queries: items.map((item) => ({
      queryKey: ["validation-result", item.id] as const,
      queryFn: () => getValidationResult(item.id),
      staleTime: 60_000,
    })),
  });
  const detailsById = useMemo(() => {
    const map = new Map<string, ValidationResult>();
    items.forEach((item, i) => {
      const q = detailQueries[i];
      if (q?.data) map.set(item.id, q.data);
    });
    return map;
  }, [items, detailQueries]);

  // Lookups for parent context
  const agentRunById = useMemo(() => {
    const m = new Map<string, AgentRunListItem>();
    for (const r of (agentRuns as AgentRunListItem[] | undefined) ?? []) {
      m.set(r.id, r);
    }
    return m;
  }, [agentRuns]);
  const workOrderById = useMemo(() => {
    const m = new Map<string, WorkOrderListItem>();
    for (const w of (workOrders as WorkOrderListItem[] | undefined) ?? []) {
      m.set(w.id, w);
    }
    return m;
  }, [workOrders]);
  const featureNodeNameById = useMemo(() => {
    const m = new Map<string, string>();
    for (const f of
      (featureNodes as FeatureNodeListItem[] | undefined) ?? []
    ) {
      m.set(f.id, f.name);
    }
    return m;
  }, [featureNodes]);

  // Sort the list by created_at (client-side) — the API returns desc,
  // but we sort again so the user can flip to oldest-first.
  const sortedItems = useMemo(() => {
    const arr = [...items];
    arr.sort((a, b) => {
      const ta = new Date(a.created_at).getTime();
      const tb = new Date(b.created_at).getTime();
      return sortOrder === "newest" ? tb - ta : ta - tb;
    });
    return arr;
  }, [items, sortOrder]);

  const passCount = items.filter((i) => i.status === "pass").length;
  const failCount = items.filter((i) => i.status === "fail").length;

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading validation results…</p>;
  }
  if (error) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load validation results.
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Aggregate summary header */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <SummaryTile label="Total" value={items.length} tone="neutral" />
        <SummaryTile label="Passed" value={passCount} tone="pass" />
        <SummaryTile label="Failed" value={failCount} tone="fail" />
        <SummaryTile
          label="Pass rate"
          value={
            items.length === 0
              ? "—"
              : `${Math.round((passCount / items.length) * 100)}%`
          }
          tone="neutral"
        />
      </div>

      {/* Filters + sort controls (VAL-VALIDATE-022) */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-neutral-500">
          {items.length} Validation Result{items.length === 1 ? "" : "s"}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-sm text-neutral-400">
            <span className="sr-only">Filter by status</span>
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
              className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-sm text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              {STATUS_FILTER_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm text-neutral-400">
            <span className="sr-only">Sort by date</span>
            <select
              aria-label="Sort by date"
              value={sortOrder}
              onChange={(e) => setSortOrder(e.target.value as SortOrder)}
              className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-sm text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              {SORT_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {sortedItems.length === 0 ? (
        <div className="flex flex-col items-center gap-4 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl">
            ✓
          </div>
          <div>
            <h2 className="text-lg font-semibold">No Validation Results yet</h2>
            <p className="mt-1 text-sm text-neutral-500">
              Validation runs automatically after a successful agent run.
              Execute a Work Order to see validation results here.
            </p>
          </div>
          <Link
            href="/agents"
            className="inline-flex h-9 items-center justify-center rounded-md border border-neutral-700 px-4 text-sm text-neutral-200 transition-colors hover:border-neutral-600 hover:bg-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            Browse Agent Runs →
          </Link>
        </div>
      ) : (
        <div className="overflow-hidden rounded-lg border border-neutral-800">
          <table className="w-full border-collapse text-sm">
            <thead className="bg-neutral-900 text-xs uppercase tracking-wide text-neutral-500">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Status
                </th>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Feature Node
                </th>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Agent Run
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Tests
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  SAST
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  QA
                </th>
                <th scope="col" className="px-3 py-2 text-left font-medium">
                  Created
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-800">
              {sortedItems.map((item) => {
                const ar = agentRunById.get(item.agent_run_id);
                const wo = ar ? workOrderById.get(ar.work_order_id) : undefined;
                const fnName = wo
                  ? featureNodeNameById.get(wo.feature_node_id)
                  : undefined;
                const detail = detailsById.get(item.id);
                const agg = computeAggregates(detail);
                const testLabel =
                  agg.testTotal !== undefined
                    ? `${agg.testPassed ?? 0}/${agg.testTotal}`
                    : detail
                      ? (() => {
                          const ph = normalisePhase(detail.test_results);
                          return ph.status === "skipped"
                            ? "skipped"
                            : ph.status === "unknown"
                              ? "—"
                              : "—";
                        })()
                      : "…";
                const sastLabel =
                  agg.sastCount !== undefined
                    ? String(agg.sastCount)
                    : detail
                      ? (() => {
                          const ph = normalisePhase(detail.sast_results);
                          return ph.status === "skipped" ? "skipped" : "—";
                        })()
                      : "…";
                const qaLabel =
                  agg.qaTotal !== undefined && agg.qaTotal > 0
                    ? `${agg.qaPassed ?? 0}/${agg.qaTotal}`
                    : detail
                      ? (() => {
                          const ph = normalisePhase(detail.qa_findings);
                          return ph.status === "skipped"
                            ? "n/a"
                            : ph.status === "pass"
                              ? "0/0"
                              : "—";
                        })()
                      : "…";
                return (
                  <tr
                    key={item.id}
                    className="bg-neutral-900/30 transition-colors hover:bg-neutral-900/70"
                  >
                    <td className="px-3 py-2.5">
                      <Link
                        href={`/validation/${item.id}`}
                        className="inline-flex items-center gap-2 focus:outline-none focus-visible:underline"
                      >
                        <OverallStatusBadge status={item.status} />
                      </Link>
                    </td>
                    <td className="px-3 py-2.5">
                      {wo ? (
                        <Link
                          href={`/blueprints/${wo.feature_node_id}`}
                          className="text-neutral-200 hover:text-orange-300 focus:outline-none focus-visible:underline"
                        >
                          {fnName ?? wo.feature_node_id.slice(0, 8)}
                        </Link>
                      ) : (
                        <span className="text-neutral-500">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <Link
                        href={`/agents/${item.agent_run_id}`}
                        className="font-mono text-xs text-orange-300 hover:underline focus:outline-none focus-visible:underline"
                      >
                        {item.agent_run_id.slice(0, 8)}
                      </Link>
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-xs tabular-nums text-neutral-300">
                      {testLabel}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-xs tabular-nums text-neutral-300">
                      {sastLabel}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-xs tabular-nums text-neutral-300">
                      {qaLabel}
                    </td>
                    <td className="px-3 py-2.5 text-left text-xs text-neutral-500">
                      <Link
                        href={`/validation/${item.id}`}
                        className="hover:text-neutral-300 focus:outline-none focus-visible:underline"
                      >
                        {formatDate(item.created_at)}
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function SummaryTile({
  label,
  value,
  tone,
}: {
  label: string;
  value: number | string;
  tone: "neutral" | "pass" | "fail";
}) {
  const toneClass =
    tone === "pass"
      ? "text-emerald-300"
      : tone === "fail"
        ? "text-red-300"
        : "text-neutral-200";
  return (
    <div className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2">
      <div className="text-[10px] font-medium uppercase tracking-wide text-neutral-500">
        {label}
      </div>
      <div className={`mt-0.5 text-lg font-semibold tabular-nums ${toneClass}`}>
        {value}
      </div>
    </div>
  );
}

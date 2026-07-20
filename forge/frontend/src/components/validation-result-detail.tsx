"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  getAgentRun,
  getValidationResult,
  getWorkOrder,
  listFeatureNodes,
} from "@/lib/api";
import type {
  AgentRun,
  FeatureNodeListItem,
  ValidationResult,
  WorkOrder,
} from "@/lib/types";
import { formatTimestamp } from "@/lib/validation";
import { OverallStatusBadge } from "./validation-status-badge";
import { ValidationTestResults } from "./validation-test-results";
import { ValidationSastFindings } from "./validation-sast-findings";
import { ValidationQaFindings } from "./validation-qa-findings";

/**Validation Result detail view (VAL-VALIDATE-013, VAL-VALIDATE-014,
 * VAL-VALIDATE-023, VAL-VALIDATE-024).
 *
 * Combines:
 * - Overall pass/fail status indicator (green check / red X)
 * - Test results section (totals, failing tests, lint findings)
 * - SAST findings section (severity-coded, sortable, scanner provenance)
 * - QA findings section (Playwright scenarios with failure screenshots)
 * - Metadata: agent run link, work order link, feature node link,
 *   follow-up Work Order link, created_at timestamp
 */

export function ValidationResultDetail({ id }: { id: string }) {
  const {
    data: vr,
    isLoading,
    error,
  } = useQuery<ValidationResult>({
    queryKey: ["validation-result", id],
    queryFn: () => getValidationResult(id),
  });

  // Fetch the parent Agent Run for context (status, models, timestamps)
  const { data: agentRun } = useQuery<AgentRun>({
    queryKey: ["agent-run", vr?.agent_run_id],
    queryFn: () => getAgentRun(vr!.agent_run_id),
    enabled: !!vr?.agent_run_id,
  });

  // Fetch the Work Order to link to the parent Feature Node
  const { data: workOrder } = useQuery<WorkOrder>({
    queryKey: ["work-order", agentRun?.work_order_id],
    queryFn: () => getWorkOrder(agentRun!.work_order_id),
    enabled: !!agentRun?.work_order_id,
  });

  // Fetch Feature Nodes once to look up the parent name
  const { data: featureNodes } = useQuery<FeatureNodeListItem[]>({
    queryKey: ["feature-nodes"],
    queryFn: () => listFeatureNodes(),
    enabled: !!workOrder?.feature_node_id,
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading validation result…</p>;
  }
  if (error || !vr) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load validation result. It may not exist.
      </div>
    );
  }

  const featureNodeName = (() => {
    if (!workOrder) return undefined;
    const nodes = (featureNodes as FeatureNodeListItem[] | undefined) ?? [];
    const node = nodes.find((n) => n.id === workOrder.feature_node_id);
    return node?.name;
  })();

  return (
    <div className="flex flex-col gap-6">
      {/* Header with overall status (VAL-VALIDATE-014) */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-2 flex flex-wrap items-center gap-3">
            <OverallStatusBadge status={vr.status} />
            <span className="text-xs text-neutral-500">
              {formatTimestamp(vr.created_at)}
            </span>
          </div>
          <h1 className="text-2xl font-bold tracking-tight">
            Validation Result
          </h1>
          <p className="mt-1 font-mono text-xs text-neutral-500">
            {vr.id}
          </p>
        </div>
        <Link
          href="/validation"
          className="inline-flex h-9 items-center justify-center rounded-md px-3 text-sm text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
        >
          ← Back to dashboard
        </Link>
      </div>

      {/* Metadata / traceability links */}
      <section>
        <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-neutral-500">
          Traceability
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <DetailRow
            label="Agent Run"
            value={agentRun ? `Run ${vr.agent_run_id.slice(0, 8)}` : vr.agent_run_id}
            link={`/agents/${vr.agent_run_id}`}
            mono
          />
          <DetailRow
            label="Work Order"
            value={workOrder?.title ?? agentRun?.work_order_id ?? "—"}
            link={
              agentRun?.work_order_id
                ? `/work-orders/${agentRun.work_order_id}`
                : undefined
            }
          />
          <DetailRow
            label="Feature Node"
            value={featureNodeName ?? workOrder?.feature_node_id ?? "—"}
            link={
              workOrder?.feature_node_id
                ? `/blueprints/${workOrder.feature_node_id}`
                : undefined
            }
          />
          <DetailRow
            label="Follow-up Work Order"
            value={
              vr.follow_up_work_order_id
                ? `WO ${vr.follow_up_work_order_id.slice(0, 8)}`
                : "None (all checks passed)"
            }
            link={
              vr.follow_up_work_order_id
                ? `/work-orders/${vr.follow_up_work_order_id}`
                : undefined
            }
            highlight={!!vr.follow_up_work_order_id}
          />
        </div>
      </section>

      {/* Test results (VAL-VALIDATE-013) */}
      <ValidationTestResults testResults={vr.test_results} />

      {/* SAST findings (VAL-VALIDATE-013, VAL-VALIDATE-023, VAL-VALIDATE-027) */}
      <ValidationSastFindings sastResults={vr.sast_results} />

      {/* QA findings (VAL-VALIDATE-013, VAL-VALIDATE-024) */}
      <ValidationQaFindings qaFindings={vr.qa_findings} />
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
            highlight ? "text-amber-300" : "text-neutral-200",
            mono ? "font-mono" : "",
          ].join(" ")}
        >
          {value}
        </span>
      )}
    </div>
  );
}

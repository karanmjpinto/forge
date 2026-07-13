"use client";

import type { AuditEvent } from "@/lib/types";

function formatTimestamp(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      month: "short",
      day: "numeric",
    });
  } catch {
    return iso;
  }
}

/**Format an audit action into a human-readable label.*/
function formatAction(action: string): string {
  const labels: Record<string, string> = {
    execution_started: "Execution Started",
    gitleaks_pass: "Gitleaks Pre-flight Passed",
    gitleaks_fail: "Gitleaks Pre-flight Failed",
    blocked: "Execution Blocked",
    orchestrator_decomposed: "Orchestrator Decomposed Work Order",
    worker_file_modified: "Worker Modified File",
    worker_completed: "Worker Completed",
    reviewer_critique: "Reviewer Critique",
    reviewer_completed: "Reviewer Completed",
    run_completed: "Agent Run Completed",
    run_failed: "Agent Run Failed",
  };
  return labels[action] ?? action.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/**Extract a summary string from audit event metadata for display.*/
function summarizeMetadata(meta: Record<string, unknown> | null): string | null {
  if (!meta) return null;
  const parts: string[] = [];

  // File path (for worker_file_modified events)
  const file = meta.file_path as string | undefined;
  const action = meta.file_action as string | undefined;
  if (file) {
    parts.push(`${action ?? "modified"}: ${file}`);
  }

  // Token info
  const tokens = meta.tokens as Record<string, number> | undefined;
  if (tokens) {
    const total = (tokens.prompt ?? 0) + (tokens.completion ?? 0);
    if (total > 0) parts.push(`${total} tokens`);
  }
  const tokenCount = meta.token_count as number | undefined;
  if (tokenCount && !tokens) {
    parts.push(`${tokenCount} tokens`);
  }

  // Cost
  const cost = meta.cost as string | number | undefined;
  if (cost != null) parts.push(`cost: ${cost}`);

  // Decision/rationale
  const decision = meta.decision as string | undefined;
  if (decision) parts.push(decision);

  const rationale = meta.rationale as string | undefined;
  if (rationale) parts.push(rationale);

  // Sub-task info
  const subTask = meta.sub_task as string | undefined;
  if (subTask) parts.push(`sub-task: ${subTask}`);

  // Review result
  const reviewResult = meta.review_result as string | undefined;
  if (reviewResult) parts.push(`review: ${reviewResult}`);

  // Gitleaks findings
  const findings = meta.findings_count as number | undefined;
  if (findings != null && findings > 0) parts.push(`${findings} secret(s) found`);

  // Retry count
  const retry = meta.retry_count as number | undefined;
  if (retry != null && retry > 0) parts.push(`retry #${retry}`);

  // Failure reason
  const reason = meta.reason as string | undefined;
  if (reason) parts.push(`reason: ${reason}`);

  return parts.length > 0 ? parts.join(" · ") : null;
}

/**Severity/style for an audit event based on its action.*/
function eventStyle(action: string): { dot: string; text: string } {
  if (action === "blocked" || action === "gitleaks_fail" || action === "run_failed") {
    return { dot: "bg-red-500", text: "text-red-300" };
  }
  if (action === "run_completed" || action === "gitleaks_pass" || action === "reviewer_completed") {
    return { dot: "bg-green-500", text: "text-green-300" };
  }
  if (action === "orchestrator_decomposed" || action === "worker_file_modified" || action === "worker_completed") {
    return { dot: "bg-orange-500", text: "text-orange-300" };
  }
  if (action === "reviewer_critique") {
    return { dot: "bg-blue-500", text: "text-blue-300" };
  }
  return { dot: "bg-neutral-500", text: "text-neutral-300" };
}

/**Audit trail timeline for an Agent Run (VAL-EXEC-015).
 *
 * Displays every agent decision, file touched, and token cost as a
 * chronological timeline. Each entry shows the timestamp, action label,
 * actor, and a summary of relevant metadata (tokens, files, rationale).
 *
 * The audit events are fetched from GET /api/audit?entity_type=agent_run
 * &entity_id={id} and displayed newest-first (matching the API order).
 */
export function AuditTrail({ events }: { events: AuditEvent[] }) {
  if (events.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-12 text-center">
        <p className="text-sm text-neutral-500">
          No audit events recorded yet. Events will appear here as the agent
          run progresses.
        </p>
      </div>
    );
  }

  return (
    <ol className="flex flex-col gap-0">
      {events.map((event, idx) => {
        const style = eventStyle(event.action);
        const summary = summarizeMetadata(event.metadata);
        return (
          <li
            key={event.id}
            className="relative flex gap-4 pb-6 last:pb-0"
          >
            {/* Timeline line */}
            {idx < events.length - 1 && (
              <span
                className="absolute left-[7px] top-4 h-full w-px bg-neutral-800"
                aria-hidden
              />
            )}
            {/* Dot */}
            <span
              className={`relative z-10 mt-1.5 h-3.5 w-3.5 shrink-0 rounded-full ${style.dot} ring-4 ring-neutral-950`}
              aria-hidden
            />
            {/* Content */}
            <div className="flex flex-1 flex-col gap-1">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className={`text-sm font-medium ${style.text}`}>
                  {formatAction(event.action)}
                </span>
                <span className="font-mono text-xs text-neutral-500">
                  {event.actor}
                </span>
              </div>
              <span className="text-xs text-neutral-600">
                {formatTimestamp(event.created_at)}
              </span>
              {summary && (
                <p className="mt-0.5 rounded-md bg-neutral-900/60 px-3 py-1.5 font-mono text-xs text-neutral-400">
                  {summary}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

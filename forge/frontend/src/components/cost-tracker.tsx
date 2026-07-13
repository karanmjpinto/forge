"use client";

import type { AuditEvent } from "@/lib/types";

/**Format a duration in seconds to a human-readable string.*/
function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}m ${s}s`;
}

/**Format a cost value (Decimal stored as string) to a readable string.*/
function formatCost(cost: string | null | undefined): string {
  if (cost == null) return "—";
  const num = parseFloat(cost);
  if (isNaN(num)) return cost;
  if (num === 0) return "$0.00";
  if (num < 0.01) return `$${num.toFixed(6)}`;
  return `$${num.toFixed(4)}`;
}

/**Sum token counts from audit event metadata.
 * Each audit event may contain metadata.tokens (prompt + completion)
 * or metadata.token_count. We aggregate all token-related fields.
 */
function sumTokens(events: AuditEvent[]): {
  prompt: number;
  completion: number;
  total: number;
} {
  let prompt = 0;
  let completion = 0;
  for (const event of events) {
    const meta = event.metadata;
    if (!meta) continue;
    const tokens = meta.tokens as Record<string, number> | undefined;
    if (tokens) {
      prompt += (tokens.prompt as number) ?? 0;
      completion += (tokens.completion as number) ?? 0;
    }
    // Also check for flat token_count field
    const tokenCount = meta.token_count as number | undefined;
    if (tokenCount && !tokens) {
      completion += tokenCount;
    }
  }
  return { prompt, completion, total: prompt + completion };
}

/**Cost tracking widget for an Agent Run (VAL-EXEC-013).
 *
 * Displays total token count (prompt + completion), estimated cost,
 * and elapsed wall-clock duration. Values update in real-time during
 * execution (via polling from the parent component) and are finalized
 * on completion.
 *
 * Token counts are aggregated from audit events which log per-LLM-call
 * token usage. The cost and duration come from the agent_runs record.
 * The parent component polls the API every 3 seconds for active runs,
 * so the displayed values stay current without client-side timers.
 */
export function CostTracker({
  cost,
  durationSeconds,
  startedAt,
  completedAt,
  status,
  auditEvents,
}: {
  cost: string | null;
  durationSeconds: number | null;
  startedAt: string | null;
  completedAt: string | null;
  status: string;
  auditEvents: AuditEvent[];
}) {
  const tokens = sumTokens(auditEvents);
  const durationDisplay = formatDuration(durationSeconds);
  const isRunning = status === "running";

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <StatCard
        label="Total Tokens"
        value={tokens.total > 0 ? tokens.total.toLocaleString() : "—"}
        sublabel={
          tokens.total > 0
            ? `${tokens.prompt.toLocaleString()} prompt + ${tokens.completion.toLocaleString()} completion`
            : undefined
        }
      />
      <StatCard
        label="Cost"
        value={formatCost(cost)}
        sublabel={cost != null ? "USD" : undefined}
      />
      <StatCard
        label="Duration"
        value={durationDisplay}
        sublabel={isRunning && !durationSeconds ? "live" : undefined}
      />
      <StatCard
        label="Status"
        value={status}
        sublabel={
          startedAt && completedAt
            ? "completed"
            : startedAt
              ? "in progress"
              : "not started"
        }
      />
    </div>
  );
}

function StatCard({
  label,
  value,
  sublabel,
}: {
  label: string;
  value: string;
  sublabel?: string;
}) {
  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 px-4 py-3">
      <p className="text-xs font-medium uppercase tracking-wide text-neutral-500">
        {label}
      </p>
      <p className="mt-1 text-lg font-semibold text-neutral-100">{value}</p>
      {sublabel && (
        <p className="mt-0.5 text-xs text-neutral-600">{sublabel}</p>
      )}
    </div>
  );
}

"use client";

import type { AuditEvent } from "@/lib/types";

/**Graph node definitions matching the LangGraph execution pipeline.
 * Each node has a label, description, and order in the pipeline.
 *
 * Pipeline: gitleaks_preflight → orchestrator → workers → reviewer → END
 * (with retry loop from reviewer back to workers on rejection)
 */
const GRAPH_NODES = [
  {
    key: "gitleaks_preflight",
    label: "Gitleaks Pre-flight",
    description: "Scanning target repo for secrets before agent execution.",
  },
  {
    key: "orchestrator",
    label: "Orchestrator Planning",
    description: "Decomposing Work Order into sub-tasks using qwen2.5:32b.",
  },
  {
    key: "worker",
    label: "Worker Executing",
    description: "Worker agents implementing code in sandboxed Docker via OpenHands.",
  },
  {
    key: "reviewer",
    label: "Reviewer Critiquing",
    description: "deepseek-r1 performing self-critique pass on the diff.",
  },
  {
    key: "completed",
    label: "Completed",
    description: "Agent run finished — diff produced and validated.",
  },
] as const;

/**Determine the current graph node from the agent run status and audit
 * events. The audit events tell us which pipeline steps have completed,
 * so the "current" node is the next step after the last completed one.
 *
 * The audit event actions for an agent run include:
 * - "execution_started" — run began
 * - "gitleaks_pass" / "gitleaks_fail" / "blocked" — pre-flight result
 * - "orchestrator_decomposed" — orchestrator completed
 * - "worker_file_modified" — worker executed (one per file)
 * - "reviewer_critique" — reviewer completed
 * - "run_completed" / "run_failed" — terminal
 */
function determineCurrentNode(
  status: string,
  gitleaksStatus: string | null,
  auditEvents: AuditEvent[],
): { currentIndex: number; completedKeys: Set<string> } {
  const completedKeys = new Set<string>();

  for (const event of auditEvents) {
    const action = event.action;
    if (action === "gitleaks_pass" || action === "gitleaks_fail" || action === "blocked") {
      completedKeys.add("gitleaks_preflight");
    }
    if (action === "orchestrator_decomposed") {
      completedKeys.add("orchestrator");
    }
    if (action === "worker_file_modified" || action === "worker_completed") {
      completedKeys.add("worker");
    }
    if (action === "reviewer_critique" || action === "reviewer_completed") {
      completedKeys.add("reviewer");
    }
    if (action === "run_completed" || action === "run_failed") {
      completedKeys.add("completed");
    }
  }

  // Terminal states
  if (status === "success" || status === "failed") {
    return { currentIndex: GRAPH_NODES.length - 1, completedKeys };
  }
  if (status === "blocked") {
    return { currentIndex: 0, completedKeys };
  }

  // For pending/running, determine current step from completed keys
  if (gitleaksStatus === "fail") {
    return { currentIndex: 0, completedKeys };
  }

  const order = ["gitleaks_preflight", "orchestrator", "worker", "reviewer", "completed"];
  let currentIndex = 0;
  for (let i = 0; i < order.length; i++) {
    if (completedKeys.has(order[i])) {
      currentIndex = i + 1;
    }
  }

  // Clamp to last node (not "completed" unless terminal)
  if (currentIndex >= GRAPH_NODES.length - 1 && status !== "success") {
    currentIndex = GRAPH_NODES.length - 2; // stay at "reviewer"
  }

  return { currentIndex, completedKeys };
}

/**Current graph node display (VAL-EXEC-012).
 *
 * Shows the LangGraph execution pipeline as a horizontal stepper with
 * the current node highlighted. Each node shows its label and description.
 * Completed nodes are marked with a checkmark. The current node is
 * highlighted with a pulsing indicator for running agent runs.
 */
export function GraphNodeStatus({
  status,
  gitleaksStatus,
  auditEvents,
}: {
  status: string;
  gitleaksStatus: string | null;
  auditEvents: AuditEvent[];
}) {
  const { currentIndex, completedKeys } = determineCurrentNode(
    status,
    gitleaksStatus,
    auditEvents,
  );

  const isRunning = status === "running" || status === "pending";

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {GRAPH_NODES.map((node, idx) => {
          const isCompleted = completedKeys.has(node.key);
          const isCurrent = idx === currentIndex;
          const isPast = idx < currentIndex;

          return (
            <div key={node.key} className="flex items-center gap-2">
              {idx > 0 && (
                <span
                  className={`h-px w-6 ${isPast ? "bg-orange-500" : "bg-neutral-700"}`}
                  aria-hidden
                />
              )}
              <div
                className={[
                  "flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm transition-colors",
                  isCurrent && isRunning
                    ? "border-orange-500 bg-orange-500/15 text-orange-200"
                    : isCompleted || isPast
                      ? "border-green-800 bg-green-950/30 text-green-300"
                      : "border-neutral-800 bg-neutral-900 text-neutral-500",
                ].join(" ")}
              >
                <span
                  className={`flex h-5 w-5 items-center justify-center rounded-full text-xs font-bold ${
                    isCompleted || isPast
                      ? "bg-green-700 text-white"
                      : isCurrent && isRunning
                        ? "bg-orange-500 text-white animate-pulse"
                        : "bg-neutral-700 text-neutral-400"
                  }`}
                  aria-hidden
                >
                  {isCompleted || isPast ? "✓" : idx + 1}
                </span>
                <span className="font-medium">{node.label}</span>
              </div>
            </div>
          );
        })}
      </div>
      {currentIndex < GRAPH_NODES.length && (
        <p className="text-sm text-neutral-400">
          <span className="font-medium text-neutral-200">
            {GRAPH_NODES[currentIndex]?.label}
          </span>
          {" — "}
          {GRAPH_NODES[currentIndex]?.description}
        </p>
      )}
    </div>
  );
}

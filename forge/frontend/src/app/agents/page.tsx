import { AgentRunList } from "@/components/agent-run-list";

export const metadata = { title: "Agents — Forge" };

/**Agent Runs list page (VAL-EXEC-012). Shows all Agent Runs with
 * real-time status updates (3s polling interval), Work Order reference,
 * gitleaks status, and timestamps. Each item links to the detail view
 * which shows the full execution pipeline, cost tracking, diff output,
 * and audit trail.
 *
 * The LangGraph execution pipeline runs as:
 * gitleaks_preflight → orchestrator → workers → reviewer → diff
 *
 * Agent runs are created by executing a Work Order via the Work Orders
 * detail page (POST /api/work-orders/{id}/execute).
 */

export default function AgentsPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Agent Runs</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Monitor multi-agent execution in real-time. Each run executes a
          Work Order through the LangGraph supervisor/worker/reviewer
          pipeline with Gitleaks pre-flight, Temporal durability, and full
          audit trail.
        </p>
      </div>
      <AgentRunList />
    </div>
  );
}

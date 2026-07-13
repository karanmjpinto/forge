import { AgentRunDetail } from "@/components/agent-run-detail";

export const metadata = { title: "Agent Run — Forge" };

/**Agent Run detail page (VAL-EXEC-012/013/014/015). Shows the full
 * execution pipeline with real-time status updates, cost tracking,
 * diff/PR output with syntax highlighting, and the complete audit trail.
 *
 * Real-time polling: the client component polls the agent run and audit
 * events every 3 seconds while the run is active (pending/running),
 * satisfying the <5s lag requirement. Polling stops automatically when
 * a terminal status is reached.
 */

export default async function AgentRunDetailPage(
  props: PageProps<"/agents/[id]">,
) {
  const { id } = await props.params;
  return (
    <div className="flex flex-col gap-6">
      <AgentRunDetail id={id} />
    </div>
  );
}

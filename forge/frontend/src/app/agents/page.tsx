import { PlaceholderSection } from "@/components/placeholder";

export const metadata = { title: "Agents — Forge" };

/**Placeholder for Multi-Agent Execution (M4). Reachable from main nav.*/

export default function AgentsPage() {
  return (
    <PlaceholderSection
      title="Agents"
      milestone="M4 — Multi-Agent Execution Engine"
      description="A LangGraph supervisor/worker/reviewer graph executes Work Orders via OpenHands SDK in sandboxed Docker containers, wrapped in Temporal for durability."
    />
  );
}

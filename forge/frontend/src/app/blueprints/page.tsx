import { PlaceholderSection } from "@/components/placeholder";

export const metadata = { title: "Blueprints — Forge" };

/**Placeholder for the Blueprint Engine (M2). Reachable from main nav
 * (VAL-CROSS-019) even though not yet implemented.*/

export default function BlueprintsPage() {
  return (
    <PlaceholderSection
      title="Blueprints"
      milestone="M2 — Blueprint Engine"
      description="Given an approved PRD, the Blueprint Engine proposes a Feature Node tree via LLM extraction (LlamaIndex + Ollama) with human-in-the-loop approval."
    />
  );
}

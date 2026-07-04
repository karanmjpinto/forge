import { PlaceholderSection } from "@/components/placeholder";

export const metadata = { title: "Work Orders — Forge" };

/**Placeholder for Work Orders (M3). Reachable from main nav.*/

export default function WorkOrdersPage() {
  return (
    <PlaceholderSection
      title="Work Orders"
      milestone="M3 — Work Order Generator"
      description="Work Orders are codebase-aware tasks generated from approved Feature Nodes, identifying files to touch, an implementation plan, and acceptance criteria."
    />
  );
}

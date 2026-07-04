import { RequirementList } from "@/components/requirement-list";

export const metadata = { title: "Requirements — Forge" };

/**Requirements list page (VAL-REQ-001/007/008). Shows all non-archived
 * PRDs with title/status/author/dates, plus empty state with Create PRD
 * CTA when no PRDs exist.*/

export default function RequirementsPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Requirements</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Product Requirements Documents (PRDs). Create, view, edit, and
          archive PRDs that drive the rest of the Forge pipeline.
        </p>
      </div>
      <RequirementList />
    </div>
  );
}

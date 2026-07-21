import { CollaborativePrdEditor } from "@/components/collab/collaborative-prd-editor";

export const metadata = { title: "New PRD — Forge" };

/**New PRD editor page (VAL-REQ-002/003/004/005).
 *
 * Uses the collaborative PRD editor. In create mode (no persisted id
 * yet), real-time collaboration isn't available until the first save
 * (since the Yjs document name is derived from the requirement id).
 */

export default function NewPrdPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">New PRD</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Write a Product Requirements Document with markdown, structured
          fields, and a required title.
        </p>
      </div>
      <CollaborativePrdEditor mode="create" />
    </div>
  );
}

import { CollaborativePrdEditor } from "@/components/collab/collaborative-prd-editor";

export const metadata = { title: "Edit PRD — Forge" };

/**Edit existing PRD (VAL-REQ-030 lifecycle: edit + save).
 *
 * Uses the collaborative PRD editor (M7 — Multiplayer) so multiple
 * users see each other's edits live with presence indicators and live
 * cursors (VAL-COLLAB-001/003/004/008). Comments on the PRD are
 * threaded (VAL-COLLAB-005/006/011).
 */

export default async function EditPrdPage(
  props: PageProps<"/requirements/[id]/edit">,
) {
  const { id } = await props.params;
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Edit PRD</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Update the PRD. Saving creates a new version (version increments).
        </p>
      </div>
      <CollaborativePrdEditor mode="edit" requirementId={id} />
    </div>
  );
}

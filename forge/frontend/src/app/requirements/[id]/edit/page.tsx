import { PrdEditor } from "@/components/prd-editor";

export const metadata = { title: "Edit PRD — Forge" };

/**Edit existing PRD (VAL-REQ-030 lifecycle: edit + save).*/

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
      <PrdEditor mode="edit" requirementId={id} />
    </div>
  );
}

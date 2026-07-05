import { FeatureNodeDetail } from "@/components/feature-node-detail";

export const metadata = { title: "Feature Node — Forge" };

/**Dedicated Feature Node detail page (VAL-BLUEPRINT-010). Shows all
 * stored fields: name, description, architectural_notes, dependencies,
 * status, parent PRD link, and approval metadata. Also lists audit
 * events for approval and rejection (VAL-BLUEPRINT-017).*/

export default async function FeatureNodeDetailPage(
  props: PageProps<"/blueprints/[id]">,
) {
  const { id } = await props.params;
  return (
    <div className="flex flex-col gap-6">
      <FeatureNodeDetail id={id} />
    </div>
  );
}

import { RequirementDetail } from "@/components/requirement-detail";

export const metadata = { title: "PRD Detail — Forge" };

/**PRD detail page showing rendered markdown and structured fields
 * (VAL-REQ-006). Provides edit and archive actions (VAL-REQ-030).*/

export default async function RequirementDetailPage(
  props: PageProps<"/requirements/[id]">,
) {
  const { id } = await props.params;
  return <RequirementDetail id={id} />;
}

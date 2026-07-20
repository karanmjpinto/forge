import { ValidationResultDetail } from "@/components/validation-result-detail";

export const metadata = { title: "Validation Result — Forge" };

/**Per-result validation detail page (VAL-VALIDATE-013, VAL-VALIDATE-014,
 * VAL-VALIDATE-023, VAL-VALIDATE-024).
 *
 * Shows the overall pass/fail status, test results, SAST findings
 * (severity-coded, sortable), and QA findings with failure screenshots.
 * Linked from the validation dashboard and from the agent run detail
 * view.
 */

export default async function ValidationResultDetailPage(
  props: PageProps<"/validation/[id]">,
) {
  const { id } = await props.params;
  return (
    <div className="flex flex-col gap-6">
      <ValidationResultDetail id={id} />
    </div>
  );
}

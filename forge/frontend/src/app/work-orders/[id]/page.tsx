import { WorkOrderDetail } from "@/components/work-order-detail";

export const metadata = { title: "Work Order — Forge" };

/**Work Order detail page (VAL-WORKORDER-011). Shows the implementation
 * plan, files to touch, acceptance criteria, and a link to the parent
 * Feature Node.*/

export default async function WorkOrderDetailPage(
  props: PageProps<"/work-orders/[id]">,
) {
  const { id } = await props.params;
  return (
    <div className="flex flex-col gap-6">
      <WorkOrderDetail id={id} />
    </div>
  );
}

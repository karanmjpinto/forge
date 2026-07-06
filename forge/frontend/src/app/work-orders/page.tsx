import { WorkOrderList } from "@/components/work-order-list";

export const metadata = { title: "Work Orders — Forge" };

/**Work Orders list page (VAL-WORKORDER-012). Shows all Work Orders with
 * title, status, and parent Feature Node reference, plus a status filter
 * (VAL-WORKORDER-022). Each item links to the detail view.*/

export default function WorkOrdersPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Work Orders</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Codebase-aware tasks generated from approved Feature Nodes. Each
          Work Order identifies files to touch, an implementation plan, and
          acceptance criteria.
        </p>
      </div>
      <WorkOrderList />
    </div>
  );
}

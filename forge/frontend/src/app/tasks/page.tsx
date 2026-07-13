import { TaskBoard } from "@/components/task-board";

export const metadata = { title: "Task Board — Forge" };

/**Fallback TaskBoard page (VAL-CROSS-032).
 *
 * When the Huly Docker stack cannot run (host RAM constraints), the
 * Forge Web UI still shows a Kanban board reading from the
 * `task_tracking` mirror table in Forge Postgres via
 * `/api/task-tracking`. Both epics (feature_node entries) and tasks
 * (work_order entries) appear as cards grouped into status columns.
 *
 * The page itself is a server component shell; the interactive board
 * lives in the `TaskBoard` client component which fetches from the API
 * with TanStack Query.
 */

export default function TaskBoardPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Task Board</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Lightweight task tracker (Huly fallback). Backed by the{" "}
          <code className="rounded bg-neutral-800 px-1 py-0.5 text-xs">
            task_tracking
          </code>{" "}
          table in Forge Postgres. Approved Feature Nodes appear as epics
          and Work Orders appear as tasks, grouped into Kanban columns by
          status.
        </p>
      </div>
      <TaskBoard />
    </div>
  );
}

// Fallback TaskBoard — replaces the Huly UI when the RAM budget cannot fit the
// Huly stack. Reads from the `task_tracking` table in Forge Postgres (wired to
// the Forge API by a later milestone). M0 ships the static scaffold.

const COLUMNS = [
  { key: "todo", label: "To Do" },
  { key: "in_progress", label: "In Progress" },
  { key: "review", label: "Review" },
  { key: "done", label: "Done" },
] as const;

export default function TaskBoardPage() {
  return (
    <main className="min-h-screen bg-neutral-50 p-8 dark:bg-neutral-950">
      <h1 className="mb-1 text-2xl font-semibold">Task Board</h1>
      <p className="mb-6 text-sm text-neutral-500">
        Lightweight task tracker (Huly fallback). Backed by the{" "}
        <code>task_tracking</code> table in Forge Postgres.
      </p>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
        {COLUMNS.map((col) => (
          <section
            key={col.key}
            className="rounded-lg border border-neutral-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900"
          >
            <h2 className="mb-3 text-sm font-medium uppercase tracking-wide text-neutral-600 dark:text-neutral-400">
              {col.label}
            </h2>
            <p className="text-xs text-neutral-400">No tasks yet.</p>
          </section>
        ))}
      </div>
    </main>
  );
}

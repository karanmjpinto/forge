/**Reusable placeholder section for not-yet-implemented Forge sections.
 * Keeps each placeholder page minimal and consistent.*/

export function PlaceholderSection({
  title,
  milestone,
  description,
}: {
  title: string;
  milestone: string;
  description: string;
}) {
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
      <div className="rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-12 text-center">
        <p className="text-sm font-medium uppercase tracking-wide text-orange-400">
          {milestone}
        </p>
        <p className="mx-auto mt-3 max-w-xl text-sm text-neutral-400">
          {description}
        </p>
        <p className="mt-4 text-xs text-neutral-600">
          This section is a placeholder. It will be implemented in a future
          milestone.
        </p>
      </div>
    </div>
  );
}

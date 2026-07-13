"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { listTaskTracking } from "@/lib/api";
import type { TaskTrackingEntry, TaskTrackingEntityType } from "@/lib/types";

/**
 * TaskBoard — fallback Kanban board backed by the `task_tracking` mirror
 * table in Forge Postgres (VAL-CROSS-032).
 *
 * When the Huly Docker stack cannot run (host RAM constraints), the
 * Forge Web UI still shows a Kanban board reading from
 * `/api/task-tracking`. Both epics (feature_node entries) and tasks
 * (work_order entries) appear as cards grouped into status columns.
 *
 * Card differentiation:
 *  - Epic cards (feature_node) render with an "Epic" badge and a
 *    purple-tinted left border.
 *  - Task cards (work_order) render with a "Task" badge and an
 *    orange-tinted left border.
 *
 * Unknown statuses (anything outside the four canonical columns) are
 * bucketed into an "Other" column so no card is silently dropped.
 */

const COLUMNS: { key: string; label: string }[] = [
  { key: "todo", label: "To Do" },
  { key: "in_progress", label: "In Progress" },
  { key: "review", label: "Review" },
  { key: "done", label: "Done" },
];

const COLUMN_KEYS = new Set(COLUMNS.map((c) => c.key));

interface EntityBadge {
  label: string;
  className: string;
  borderClass: string;
}

function entityBadge(entityType: string): EntityBadge {
  if (entityType === "feature_node") {
    return {
      label: "Epic",
      className: "bg-purple-900/70 text-purple-200",
      borderClass: "border-l-purple-500",
    };
  }
  return {
    label: "Task",
    className: "bg-orange-900/70 text-orange-200",
    borderClass: "border-l-orange-500",
  };
}

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  } catch {
    return iso;
  }
}

function bucketByStatus(entries: TaskTrackingEntry[]) {
  const buckets = new Map<string, TaskTrackingEntry[]>();
  for (const col of COLUMNS) buckets.set(col.key, []);
  const other: TaskTrackingEntry[] = [];
  for (const entry of entries) {
    if (COLUMN_KEYS.has(entry.status)) {
      buckets.get(entry.status)!.push(entry);
    } else {
      other.push(entry);
    }
  }
  return { buckets, other };
}

export function TaskBoard() {
  const {
    data: entries,
    isLoading,
    error,
  } = useQuery({
    queryKey: ["task-tracking"],
    queryFn: () => listTaskTracking(),
  });

  const { buckets, other } = useMemo(
    () => bucketByStatus((entries as TaskTrackingEntry[] | undefined) ?? []),
    [entries],
  );

  if (isLoading) {
    return (
      <p className="text-sm text-neutral-500">Loading task board…</p>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200"
      >
        Failed to load the task board. The task tracking API may be
        unavailable.
      </div>
    );
  }

  const allEntries = (entries as TaskTrackingEntry[] | undefined) ?? [];
  const epicCount = allEntries.filter(
    (e) => e.entity_type === ("feature_node" as TaskTrackingEntityType),
  ).length;
  const taskCount = allEntries.length - epicCount;

  if (allEntries.length === 0) {
    return (
      <div className="flex flex-col items-center gap-4 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-16 text-center">
        <div
          aria-hidden
          className="flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl"
        >
          🗂️
        </div>
        <div>
          <h2 className="text-lg font-semibold">No tasks yet</h2>
          <p className="mt-1 text-sm text-neutral-500">
            The task tracking mirror is empty. Approved Feature Nodes and
            generated Work Orders will appear here as epics and tasks.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-4 text-sm text-neutral-400">
        <span>
          {allEntries.length} entr{allEntries.length === 1 ? "y" : "ies"}
        </span>
        <span aria-hidden className="text-neutral-700">
          |
        </span>
        <span className="text-purple-300">{epicCount} epic{epicCount === 1 ? "" : "s"}</span>
        <span className="text-orange-300">{taskCount} task{taskCount === 1 ? "" : "s"}</span>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
        {COLUMNS.map((col) => {
          const colEntries = buckets.get(col.key) ?? [];
          return (
            <section
              key={col.key}
              aria-label={col.label}
              className="flex flex-col gap-3 rounded-lg border border-neutral-800 bg-neutral-900/60 p-3"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-medium uppercase tracking-wide text-neutral-400">
                  {col.label}
                </h2>
                <span
                  aria-label={`${col.label} count`}
                  className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-400"
                >
                  {colEntries.length}
                </span>
              </div>
              {colEntries.length === 0 ? (
                <p className="text-xs text-neutral-600">No cards.</p>
              ) : (
                <ul className="flex flex-col gap-2">
                  {colEntries.map((entry) => (
                    <TaskCard key={entry.id} entry={entry} />
                  ))}
                </ul>
              )}
            </section>
          );
        })}
      </div>

      {other.length > 0 && (
        <section
          aria-label="Other statuses"
          className="flex flex-col gap-3 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/40 p-3"
        >
          <h2 className="text-sm font-medium uppercase tracking-wide text-neutral-500">
            Other statuses
          </h2>
          <ul className="flex flex-col gap-2">
            {other.map((entry) => (
              <TaskCard key={entry.id} entry={entry} showStatus />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function TaskCard({
  entry,
  showStatus = false,
}: {
  entry: TaskTrackingEntry;
  showStatus?: boolean;
}) {
  const badge = entityBadge(entry.entity_type);
  return (
    <li
      className={`rounded-md border border-neutral-800 border-l-2 ${badge.borderClass} bg-neutral-900 px-3 py-2.5`}
      data-entity-type={entry.entity_type}
      data-status={entry.status}
    >
      <div className="flex items-center gap-2">
        <span
          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${badge.className}`}
        >
          {badge.label}
        </span>
        {showStatus && (
          <span className="rounded bg-neutral-800 px-1.5 py-0.5 text-[10px] font-medium text-neutral-300">
            {entry.status}
          </span>
        )}
      </div>
      <p className="mt-1.5 text-sm font-medium text-neutral-100">
        {entry.title}
      </p>
      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
        <span title={entry.entity_id}>
          {entry.entity_id.slice(0, 8)}
        </span>
        {entry.assignee && (
          <span aria-label="assignee">@{entry.assignee}</span>
        )}
        <span aria-hidden className="text-neutral-700">
          ·
        </span>
        <span>{formatDate(entry.created_at)}</span>
      </div>
    </li>
  );
}

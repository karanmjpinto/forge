"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { archiveRequirement, listRequirements } from "@/lib/api";
import type { RequirementStatus } from "@/lib/types";

const STATUS_STYLES: Record<RequirementStatus, string> = {
  draft: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  archived: "bg-zinc-800 text-zinc-400",
};

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

/**Requirements list with create CTA and empty state (VAL-REQ-007/008,
 * VAL-CROSS-020/021). Each item links to the detail view and offers an
 * archive action.*/

export function RequirementList() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["requirements"],
    queryFn: () => listRequirements(100, 0),
  });

  const archiveMutation = useMutation({
    mutationFn: (id: string) => archiveRequirement(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["requirements"] }),
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading requirements…</p>;
  }
  if (error) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load requirements.
      </div>
    );
  }

  const items = data?.items ?? [];

  if (items.length === 0) {
    return (
      <div className="flex flex-col items-center gap-4 rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-16 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl">
          📝
        </div>
        <div>
          <h2 className="text-lg font-semibold">No PRDs yet</h2>
          <p className="mt-1 text-sm text-neutral-500">
            Create your first Product Requirements Document to get started.
          </p>
        </div>
        <Link
          href="/requirements/new"
          className="inline-flex h-10 items-center justify-center rounded-md bg-orange-500 px-5 text-sm font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
        >
          Create PRD
        </Link>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <p className="text-sm text-neutral-500">
          {items.length} PRD{items.length === 1 ? "" : "s"}
        </p>
        <Link
          href="/requirements/new"
          className="inline-flex h-9 items-center justify-center rounded-md bg-orange-500 px-4 text-sm font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
        >
          + New PRD
        </Link>
      </div>
      <ul className="flex flex-col gap-2">
        {items.map((r) => (
          <li
            key={r.id}
            className="flex flex-wrap items-center gap-3 rounded-md border border-neutral-800 bg-neutral-900 px-4 py-3 transition-colors hover:border-neutral-700"
          >
            <Link
              href={`/requirements/${r.id}`}
              className="flex-1 font-medium text-neutral-100 hover:text-orange-300 focus:outline-none focus-visible:underline"
            >
              {r.title}
            </Link>
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLES[r.status] ?? STATUS_STYLES.draft}`}
            >
              {r.status}
            </span>
            <span className="text-xs text-neutral-500">{r.author}</span>
            <span className="text-xs text-neutral-600">
              {formatDate(r.created_at)}
            </span>
            <button
              type="button"
              onClick={() => archiveMutation.mutate(r.id)}
              disabled={archiveMutation.isPending}
              className="rounded border border-neutral-700 px-2 py-0.5 text-xs text-neutral-400 transition-colors hover:border-red-800 hover:text-red-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:opacity-60"
              aria-label={`Archive ${r.title}`}
            >
              Archive
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { archiveRequirement, getRequirement } from "@/lib/api";
import { MarkdownView } from "./markdown-view";
import { StructuredFieldsDisplay } from "./structured-fields-form";

const STATUS_LABEL: Record<string, string> = {
  draft: "Draft",
  approved: "Approved",
  archived: "Archived",
};

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

/**PRD detail view showing rendered markdown and structured fields
 * (VAL-REQ-006). Provides edit and archive actions for full lifecycle
 * (VAL-REQ-030).*/

export function RequirementDetail({ id }: { id: string }) {
  const qc = useQueryClient();

  const { data, isLoading, error } = useQuery({
    queryKey: ["requirement", id],
    queryFn: () => getRequirement(id),
  });

  const archiveMutation = useMutation({
    mutationFn: () => archiveRequirement(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["requirements"] });
      qc.invalidateQueries({ queryKey: ["requirement", id] });
    },
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading PRD…</p>;
  }
  if (error || !data) {
    return (
      <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
        Failed to load PRD. It may not exist.
      </div>
    );
  }

  const r = data;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-1 flex items-center gap-3">
            <span className="rounded bg-neutral-800 px-2 py-0.5 text-xs font-medium uppercase text-neutral-300">
              {STATUS_LABEL[r.status] ?? r.status}
            </span>
            <span className="text-xs text-neutral-500">
              v{r.version} · by {r.author}
            </span>
          </div>
          <h1 className="text-2xl font-bold tracking-tight">{r.title}</h1>
          <p className="mt-1 text-xs text-neutral-600">
            Created {formatDate(r.created_at)} · Updated{" "}
            {formatDate(r.updated_at)}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            href={`/requirements/${r.id}/edit`}
            className="inline-flex h-9 items-center justify-center rounded-md border border-neutral-700 px-4 text-sm font-medium text-neutral-200 transition-colors hover:bg-neutral-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950"
          >
            Edit
          </Link>
          {r.status !== "archived" && (
            <button
              type="button"
              onClick={() => archiveMutation.mutate()}
              disabled={archiveMutation.isPending}
              className="inline-flex h-9 items-center justify-center rounded-md border border-neutral-700 px-4 text-sm font-medium text-neutral-300 transition-colors hover:border-red-800 hover:text-red-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 focus-visible:ring-offset-2 focus-visible:ring-offset-neutral-950 disabled:opacity-60"
            >
              {archiveMutation.isPending ? "Archiving…" : "Archive"}
            </button>
          )}
          <Link
            href="/requirements"
            className="inline-flex h-9 items-center justify-center rounded-md px-3 text-sm text-neutral-400 hover:text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            ← Back to list
          </Link>
        </div>
      </div>

      {archiveMutation.isSuccess && (
        <div className="rounded-md border border-green-900 bg-green-950/40 p-3 text-sm text-green-200">
          PRD archived. It will no longer appear in the requirements list.
        </div>
      )}

      <section>
        <h2 className="mb-3 text-lg font-semibold">Structured Fields</h2>
        <StructuredFieldsDisplay fields={r.structured_fields} />
      </section>

      <section>
        <h2 className="mb-3 text-lg font-semibold">Content</h2>
        <div className="rounded-md border border-neutral-800 bg-neutral-900/60 p-5">
          <MarkdownView content={r.content} />
        </div>
      </section>
    </div>
  );
}

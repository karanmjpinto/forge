"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listFeatureNodes } from "@/lib/api";
import type { FeatureNodeListItem } from "@/lib/types";
import { FeatureNodeTree } from "./feature-node-tree";
import { FeatureNodeDetail } from "./feature-node-detail";
import { BlueprintExtraction } from "./blueprint-extraction";

/**Blueprints page: Feature Node tree viewer with parent-child hierarchy
 * (VAL-BLUEPRINT-002/009), inline detail panel showing all stored fields
 * (VAL-BLUEPRINT-010), and an extraction panel with approval/rejection
 * controls (VAL-BLUEPRINT-003/004/005/016/017).
 *
 * Approval metadata (who, when) and audit events for approval and
 * rejection are surfaced via the detail panel and the audit API.*/

export function BlueprintView() {
  const [selectedId, setSelectedId] = useState<string | undefined>();

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["feature-nodes"],
    queryFn: () => listFeatureNodes(),
  });

  const nodes = data ?? [];

  function handleSelect(node: FeatureNodeListItem) {
    setSelectedId(node.id);
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Blueprints</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Feature Node trees proposed by the Blueprint Engine from approved
          PRDs. Review the hierarchy, approve or reject proposed trees, and
          inspect each node&apos;s full details.
        </p>
      </div>

      <BlueprintExtraction
        onApproved={() => refetch()}
        onRejected={() => refetch()}
      />

      <section>
        <h2 className="mb-3 text-lg font-semibold">Feature Node Tree</h2>
        {isLoading ? (
          <p className="text-sm text-neutral-500">Loading feature nodes…</p>
        ) : error ? (
          <div className="rounded-md border border-red-900 bg-red-950/40 p-4 text-sm text-red-200">
            Failed to load feature nodes.
          </div>
        ) : nodes.length === 0 ? (
          <div className="rounded-lg border border-dashed border-neutral-800 bg-neutral-900/50 px-6 py-12 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-neutral-800 text-2xl">
              🌳
            </div>
            <h3 className="mt-3 text-lg font-semibold">No Feature Nodes yet</h3>
            <p className="mx-auto mt-1 max-w-md text-sm text-neutral-500">
              Run an extraction from an approved PRD above. Once approved, the
              committed Feature Node tree will appear here.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <div className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4">
              <FeatureNodeTree
                nodes={nodes}
                onSelectNode={handleSelect}
                selectedId={selectedId}
              />
            </div>
            <div className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4">
              <FeatureNodeDetail id={selectedId} />
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

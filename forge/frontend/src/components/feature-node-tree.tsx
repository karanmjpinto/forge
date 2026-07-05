"use client";

import { useState } from "react";
import Link from "next/link";
import type { FeatureNodeListItem } from "@/lib/types";

const STATUS_STYLES: Record<string, string> = {
  proposed: "bg-neutral-700 text-neutral-200",
  approved: "bg-green-900 text-green-200",
  in_progress: "bg-blue-900 text-blue-200",
  done: "bg-emerald-900 text-emerald-200",
  rejected: "bg-red-900 text-red-200",
};

interface TreeNode {
  node: FeatureNodeListItem;
  children: TreeNode[];
  depth: number;
}

/**Build a forest of TreeNodes from a flat list of FeatureNodes, keyed by
 * parent_id. Roots are nodes with parent_id === null. Returns the roots
 * sorted by created_at ascending so the tree is stable across refetches.*/
export function buildTree(nodes: FeatureNodeListItem[]): TreeNode[] {
  const byId = new Map<string, FeatureNodeListItem>();
  for (const n of nodes) byId.set(n.id, n);

  const childrenOf = new Map<string | null, FeatureNodeListItem[]>();
  for (const n of nodes) {
    const key = n.parent_id;
    const arr = childrenOf.get(key) ?? [];
    arr.push(n);
    childrenOf.set(key, arr);
  }
  for (const arr of childrenOf.values()) {
    arr.sort((a, b) => a.created_at.localeCompare(b.created_at));
  }

  function build(parentId: string | null, depth: number): TreeNode[] {
    const kids = childrenOf.get(parentId) ?? [];
    return kids.map((node) => ({
      node,
      children: build(node.id, depth + 1),
      depth,
    }));
  }

  return build(null, 0);
}

interface TreeRowProps {
  treeNode: TreeNode;
  expanded: Set<string>;
  onToggle: (id: string) => void;
  selectedId?: string;
  onSelect: (id: string) => void;
}

function TreeRow({
  treeNode,
  expanded,
  onToggle,
  selectedId,
  onSelect,
}: TreeRowProps) {
  const { node, children, depth } = treeNode;
  const hasChildren = children.length > 0;
  const isExpanded = expanded.has(node.id);
  const isSelected = selectedId === node.id;

  return (
    <li
      role="treeitem"
      aria-expanded={hasChildren ? isExpanded : undefined}
      aria-selected={isSelected}
    >
      <div
        className={[
          "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors",
          isSelected
            ? "bg-orange-500/15 text-orange-200"
            : "hover:bg-neutral-800/70 text-neutral-200",
        ].join(" ")}
        style={{ paddingLeft: `${depth * 1.5 + 0.5}rem` }}
      >
        {hasChildren ? (
          <button
            type="button"
            onClick={() => onToggle(node.id)}
            aria-label={isExpanded ? "Collapse" : "Expand"}
            className="inline-flex h-5 w-5 items-center justify-center rounded text-neutral-400 hover:bg-neutral-700 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            {isExpanded ? "▾" : "▸"}
          </button>
        ) : (
          <span aria-hidden className="inline-flex h-5 w-5 items-center justify-center text-neutral-600">
            •
          </span>
        )}
        <button
          type="button"
          onClick={() => onSelect(node.id)}
          className="flex-1 truncate text-left focus:outline-none focus-visible:underline"
        >
          {node.name}
        </button>
        <span
          className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${STATUS_STYLES[node.status] ?? STATUS_STYLES.proposed}`}
        >
          {node.status}
        </span>
        <Link
          href={`/blueprints/${node.id}`}
          className="text-xs text-neutral-500 hover:text-orange-300 focus:outline-none focus-visible:underline"
          aria-label={`View details for ${node.name}`}
        >
          details
        </Link>
      </div>
      {hasChildren && isExpanded && (
        <ul role="group" className="flex flex-col">
          {children.map((child) => (
            <TreeRow
              key={child.node.id}
              treeNode={child}
              expanded={expanded}
              onToggle={onToggle}
              selectedId={selectedId}
              onSelect={onSelect}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

interface FeatureNodeTreeProps {
  nodes: FeatureNodeListItem[];
  /**Called when a node is selected in the tree (e.g. to show detail panel).*/
  onSelectNode?: (node: FeatureNodeListItem) => void;
  selectedId?: string;
}

/**Hierarchical Feature Node tree viewer (VAL-BLUEPRINT-002/009).

Renders parent-child relationships with indentation and expand/collapse
controls. Each row shows the node name, a status badge, and a link to the
dedicated detail page. Selecting a row calls onSelectNode with the
list-item so a parent component can render an inline detail panel.*/

export function FeatureNodeTree({
  nodes,
  onSelectNode,
  selectedId,
}: FeatureNodeTreeProps) {
  const roots = buildTree(nodes);
  // Default: expand all roots so the hierarchy is visible on first render.
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set(roots.filter((r) => r.children.length > 0).map((r) => r.node.id)),
  );

  function toggle(id: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function handleSelect(id: string) {
    const node = nodes.find((n) => n.id === id);
    if (node) onSelectNode?.(node);
  }

  if (roots.length === 0) {
    return (
      <p className="text-sm text-neutral-500">
        No Feature Nodes have been committed yet. Run an extraction from an
        approved PRD and approve the proposed tree.
      </p>
    );
  }

  return (
    <ul role="tree" className="flex flex-col gap-0.5">
      {roots.map((root) => (
        <TreeRow
          key={root.node.id}
          treeNode={root}
          expanded={expanded}
          onToggle={toggle}
          selectedId={selectedId}
          onSelect={handleSelect}
        />
      ))}
    </ul>
  );
}

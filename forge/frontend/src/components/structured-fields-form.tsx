"use client";

import { useState } from "react";
import type { StructuredFields } from "@/lib/types";

/**Editor for the four structured PRD fields: goals, non-goals, success
 * metrics, constraints. Each field is a list of strings edited as a
 * textarea (one item per line). Distinct from the freeform markdown body
 * (VAL-REQ-003).*/

interface FieldDef {
  key: keyof Pick<
    StructuredFields,
    "goals" | "non_goals" | "success_metrics" | "constraints"
  >;
  label: string;
  hint: string;
}

const FIELDS: FieldDef[] = [
  { key: "goals", label: "Goals", hint: "What this PRD aims to achieve (one per line)" },
  { key: "non_goals", label: "Non-Goals", hint: "Explicitly out of scope (one per line)" },
  { key: "success_metrics", label: "Success Metrics", hint: "How success is measured (one per line)" },
  { key: "constraints", label: "Constraints", hint: "Technical, budget, or timeline constraints (one per line)" },
];

function linesToList(value: string): string[] {
  return value
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
}

function listToLines(list?: string[] | null): string {
  return (list ?? []).join("\n");
}

interface Props {
  initial?: StructuredFields | null;
  onChange: (fields: StructuredFields) => void;
}

export function StructuredFieldsForm({ initial, onChange }: Props) {
  const [text, setText] = useState<Record<string, string>>({
    goals: listToLines(initial?.goals),
    non_goals: listToLines(initial?.non_goals),
    success_metrics: listToLines(initial?.success_metrics),
    constraints: listToLines(initial?.constraints),
  });

  function update(key: string, value: string) {
    const next = { ...text, [key]: value };
    setText(next);
    const fields: StructuredFields = {};
    for (const f of FIELDS) {
      const items = linesToList(next[f.key]);
      if (items.length > 0) fields[f.key] = items;
    }
    onChange(fields);
  }

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {FIELDS.map((f) => (
        <div key={f.key}>
          <label
            htmlFor={`sf-${f.key}`}
            className="mb-1 block text-sm font-medium text-neutral-200"
          >
            {f.label}
          </label>
          <textarea
            id={`sf-${f.key}`}
            value={text[f.key]}
            onChange={(e) => update(f.key, e.target.value)}
            placeholder={f.hint}
            rows={4}
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
          <p className="mt-1 text-xs text-neutral-500">{f.hint}</p>
        </div>
      ))}
    </div>
  );
}

/**Read-only display of structured fields (used in detail view).*/
export function StructuredFieldsDisplay({
  fields,
}: {
  fields: StructuredFields | null;
}) {
  const entries = FIELDS.map((f) => ({
    label: f.label,
    items: (fields?.[f.key] as string[] | undefined) ?? [],
  })).filter((e) => e.items.length > 0);

  if (entries.length === 0) {
    return (
      <p className="text-sm text-neutral-500">No structured fields provided.</p>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {entries.map((e) => (
        <div
          key={e.label}
          className="rounded-md border border-neutral-800 bg-neutral-900 p-4"
        >
          <h3 className="mb-2 text-sm font-semibold text-neutral-200">
            {e.label}
          </h3>
          <ul className="list-inside list-disc text-sm text-neutral-300">
            {e.items.map((item, i) => (
              <li key={i}>{item}</li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

/**Helper to render a field label (used in tests).*/
export function fieldLabel(key: string): string {
  const found = FIELDS.find((f) => f.key === key);
  return found ? found.label : key;
}

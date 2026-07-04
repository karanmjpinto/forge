"use client";

import { MarkdownView } from "./markdown-view";

/**Markdown editor with live preview side-by-side (VAL-REQ-002).*/

interface Props {
  value: string;
  onChange: (value: string) => void;
  label?: string;
  id?: string;
}

export function MarkdownEditor({ value, onChange, label, id }: Props) {
  return (
    <div>
      {label && (
        <label
          htmlFor={id ?? "markdown-editor"}
          className="mb-1 block text-sm font-medium text-neutral-200"
        >
          {label}
        </label>
      )}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div>
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-neutral-500">
            Markdown
          </span>
          <textarea
            id={id ?? "markdown-editor"}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            rows={20}
            placeholder="# PRD Title\n\n## Background\nDescribe the problem..."
            className="h-full min-h-[24rem] w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 font-mono text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500"
          />
        </div>
        <div>
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-neutral-500">
            Preview
          </span>
          <div className="h-full min-h-[24rem] overflow-y-auto rounded-md border border-neutral-800 bg-neutral-900/60 px-4 py-3">
            {value.trim() ? (
              <MarkdownView content={value} />
            ) : (
              <p className="text-sm text-neutral-600">
                Live preview appears here as you type.
              </p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

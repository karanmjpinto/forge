"use client";

import { useMemo, useState } from "react";

/**A single parsed line from a unified diff.*/
interface DiffLine {
  type: "context" | "add" | "remove" | "hunk" | "meta";
  content: string;
  oldLineNo?: number;
  newLineNo?: number;
}

/**A group of diff lines belonging to a single file.*/
interface DiffFile {
  oldPath: string;
  newPath: string;
  lines: DiffLine[];
}

/**Parse a unified diff string into file groups with structured lines.
 *
 * Unified diff format:
 *   diff --git a/path b/path
 *   --- a/path
 *   +++ b/path
 *   @@ -old_start,old_len +new_start,new_len @@
 *    context line
 *   +added line
 *   -removed line
 */
function parseDiff(diff: string): DiffFile[] {
  const lines = diff.split("\n");
  const files: DiffFile[] = [];
  let currentFile: DiffFile | null = null;
  let oldLine = 0;
  let newLine = 0;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];

    // "diff --git" starts a new file section
    if (line.startsWith("diff --git")) {
      if (currentFile && currentFile.lines.length > 0) {
        files.push(currentFile);
      }
      currentFile = { oldPath: "", newPath: "", lines: [] };
      continue;
    }

    // "--- " and "+++ " set the file paths for the current file
    if (line.startsWith("--- ")) {
      if (!currentFile) {
        currentFile = { oldPath: "", newPath: "", lines: [] };
      }
      // If this file already has non-meta lines (actual diff content),
      // it's a new file section without a diff --git header — push and
      // start fresh. But if it only has meta lines (e.g. "index ..." from
      // a diff --git header), just update the paths on the current file.
      const hasContent = currentFile.lines.some(
        (l) => l.type !== "meta",
      );
      if (hasContent) {
        files.push(currentFile);
        currentFile = { oldPath: "", newPath: "", lines: [] };
      }
      const oldPath = line.slice(4).replace(/^a\//, "").replace(/^\/dev\/null$/, "");
      currentFile.oldPath = oldPath;
      currentFile.lines.push({ type: "meta", content: line });
      // Consume the +++ line
      const nextLine = lines[i + 1] ?? "";
      if (nextLine.startsWith("+++ ")) {
        currentFile.newPath = nextLine.slice(4).replace(/^b\//, "");
        currentFile.lines.push({ type: "meta", content: nextLine });
        i++;
      }
      continue;
    }

    if (!currentFile) {
      // Handle diffs that start without a diff --git or --- header
      if (line.startsWith("+++ ")) {
        currentFile = {
          oldPath: "",
          newPath: line.slice(4).replace(/^b\//, ""),
          lines: [{ type: "meta", content: line }],
        };
        continue;
      }
      continue;
    }

    // Hunk header
    if (line.startsWith("@@")) {
      const match = line.match(/@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
      if (match) {
        oldLine = parseInt(match[1], 10);
        newLine = parseInt(match[2], 10);
      }
      currentFile.lines.push({ type: "hunk", content: line });
      continue;
    }

    // Regular lines
    if (line.startsWith("+")) {
      currentFile.lines.push({
        type: "add",
        content: line.slice(1),
        newLineNo: newLine++,
      });
    } else if (line.startsWith("-")) {
      currentFile.lines.push({
        type: "remove",
        content: line.slice(1),
        oldLineNo: oldLine++,
      });
    } else if (line.startsWith(" ")) {
      currentFile.lines.push({
        type: "context",
        content: line.slice(1),
        oldLineNo: oldLine++,
        newLineNo: newLine++,
      });
    } else if (line === "") {
      currentFile.lines.push({ type: "context", content: "" });
    } else {
      // Meta line (e.g., "new file mode", "index ...")
      currentFile.lines.push({ type: "meta", content: line });
    }
  }

  if (currentFile && currentFile.lines.length > 0) {
    files.push(currentFile);
  }

  return files;
}

function lineClass(type: DiffLine["type"]): string {
  switch (type) {
    case "add":
      return "bg-green-950/50 text-green-200";
    case "remove":
      return "bg-red-950/50 text-red-200";
    case "hunk":
      return "bg-blue-950/40 text-blue-300";
    case "meta":
      return "text-neutral-500";
    default:
      return "text-neutral-300";
  }
}

function signFor(type: DiffLine["type"]): string {
  switch (type) {
    case "add":
      return "+";
    case "remove":
      return "-";
    default:
      return " ";
  }
}

/**Render a unified diff with syntax highlighting (VAL-EXEC-014).
 *
 * Parses the diff into file groups, displays each file's changes with
 * add/remove line indicators, line numbers, and color-coded highlighting.
 * Collapsible per-file sections with a summary of additions/removals.
 */
export function DiffViewer({ diff }: { diff: string }) {
  const [collapsedFiles, setCollapsedFiles] = useState<Set<string>>(new Set());

  const files = useMemo(() => parseDiff(diff), [diff]);

  const toggleFile = (path: string) => {
    setCollapsedFiles((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  if (files.length === 0) {
    // Non-unified or empty diff — show raw
    if (diff.trim().length === 0) {
      return (
        <p className="text-sm text-neutral-500">
          No diff produced (empty or trivial).
        </p>
      );
    }
    return (
      <pre className="overflow-x-auto rounded-md border border-neutral-800 bg-neutral-900 p-4 text-xs text-neutral-300">
        {diff}
      </pre>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      {files.map((file, idx) => {
        const path = file.newPath || file.oldPath;
        const additions = file.lines.filter((l) => l.type === "add").length;
        const removals = file.lines.filter((l) => l.type === "remove").length;
        const isCollapsed = collapsedFiles.has(`${idx}-${path}`);

        return (
          <div
            key={`${idx}-${path}`}
            className="overflow-hidden rounded-lg border border-neutral-800 bg-neutral-900"
          >
            <button
              onClick={() => toggleFile(`${idx}-${path}`)}
              className="flex w-full items-center gap-3 border-b border-neutral-800 bg-neutral-850 px-4 py-2.5 text-left transition-colors hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
              aria-expanded={!isCollapsed}
            >
              <span
                className="text-xs text-neutral-500 transition-transform"
                aria-hidden
              >
                {isCollapsed ? "▶" : "▼"}
              </span>
              <span className="flex-1 truncate font-mono text-xs text-neutral-200">
                {path}
              </span>
              <span className="text-xs font-medium text-green-400">
                {`+${additions}`}
              </span>
              <span className="text-xs font-medium text-red-400">
                {`-${removals}`}
              </span>
            </button>
            {!isCollapsed && (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse font-mono text-xs">
                  <tbody>
                    {file.lines.map((line, lineIdx) => (
                      <tr key={lineIdx} className={lineClass(line.type)}>
                        <td className="w-10 select-none px-2 text-right text-neutral-600">
                          {line.oldLineNo ?? ""}
                        </td>
                        <td className="w-10 select-none px-2 text-right text-neutral-600">
                          {line.newLineNo ?? ""}
                        </td>
                        <td className="w-4 select-none px-1 text-center">
                          {signFor(line.type)}
                        </td>
                        <td className="whitespace-pre-wrap break-all px-2 py-0.5">
                          {line.content || "\u00A0"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

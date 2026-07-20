"use client";

/**SAST findings section of the validation result detail view
 * (VAL-VALIDATE-013, VAL-VALIDATE-023, VAL-VALIDATE-027).
 *
 * Renders deterministic SAST findings (Bandit + ESLint security) with
 * severity-coded badges (red=high, orange=medium, yellow=low) and a
 * sort control allowing the user to sort by severity, file, or scanner
 * provenance. LLM reviewer findings are shown in a separate,
 * non-authoritative subsection (VAL-GOV-012, VAL-VALIDATE-006).
 */

import { useMemo, useState } from "react";
import {
  extractLlmReviewerFindings,
  extractSastFindings,
  formatDuration,
  formatTimestamp,
  normalisePhase,
  readSastTotals,
  severityBadgeClass,
  severityRank,
} from "@/lib/validation";
import type { SastFinding } from "@/lib/types";
import { ValidationSectionHeader } from "./validation-status-badge";

type SortKey = "severity" | "file" | "scanner" | "rule";

const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: "severity", label: "Severity" },
  { value: "file", label: "File" },
  { value: "scanner", label: "Scanner" },
  { value: "rule", label: "Rule ID" },
];

function FindingRow({ finding }: { finding: SastFinding }) {
  const severity = typeof finding.severity === "string" ? finding.severity : undefined;
  const file = typeof finding.file === "string" ? finding.file : "";
  const line = typeof finding.line === "number" ? finding.line : null;
  const ruleId = typeof finding.rule_id === "string" ? finding.rule_id : "";
  const cwe = typeof finding.cwe === "string" ? finding.cwe : null;
  const confidence =
    typeof finding.confidence === "string" ? finding.confidence : null;
  const message = typeof finding.message === "string" ? finding.message : "";
  const scanner =
    typeof finding.scanner === "string" ? finding.scanner : null;
  const source =
    typeof finding.source === "string" ? finding.source : null;
  const provenance = source ?? scanner ?? "unknown";

  return (
    <li className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${severityBadgeClass(severity)}`}
          aria-label={`Severity ${severity ?? "unknown"}`}
        >
          {severity ?? "unknown"}
        </span>
        {cwe ? (
          <span className="rounded bg-neutral-800 px-1.5 py-0.5 font-mono text-[10px] text-neutral-300">
            CWE-{cwe}
          </span>
        ) : null}
        {confidence ? (
          <span className="text-[10px] uppercase text-neutral-500">
            conf: {confidence}
          </span>
        ) : null}
        <span className="ml-auto font-mono text-[10px] text-orange-300">
          {provenance}
        </span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-baseline gap-2">
        {ruleId ? (
          <span className="font-mono text-xs text-orange-300">{ruleId}</span>
        ) : null}
        <span className="font-mono text-xs text-neutral-400">
          {file}
          {line !== null ? `:${line}` : ""}
        </span>
      </div>
      {message ? (
        <p className="mt-1 text-sm text-neutral-200">{message}</p>
      ) : null}
    </li>
  );
}

export function ValidationSastFindings({
  sastResults,
}: {
  sastResults: Record<string, unknown> | null;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("severity");
  const [sortDesc, setSortDesc] = useState(true);

  const phase = normalisePhase(sastResults);
  const totals = readSastTotals(sastResults);
  const findings = extractSastFindings(sastResults);
  const llmFindings = extractLlmReviewerFindings(sastResults);

  const sortedFindings = useMemo(() => {
    const arr = [...findings];
    arr.sort((a, b) => {
      let cmp = 0;
      if (sortKey === "severity") {
        cmp = severityRank(a.severity) - severityRank(b.severity);
      } else if (sortKey === "file") {
        cmp = String(a.file ?? "").localeCompare(String(b.file ?? ""));
      } else if (sortKey === "scanner") {
        cmp = String(a.source ?? a.scanner ?? "").localeCompare(
          String(b.source ?? b.scanner ?? ""),
        );
      } else if (sortKey === "rule") {
        cmp = String(a.rule_id ?? "").localeCompare(String(b.rule_id ?? ""));
      }
      return sortDesc ? -cmp : cmp;
    });
    return arr;
  }, [findings, sortKey, sortDesc]);

  const totalFindings = totals.totalFindings ?? findings.length;

  return (
    <section
      aria-label="SAST findings"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <ValidationSectionHeader
        title="SAST findings"
        status={phase.status}
        summary={
          phase.error ? (
            <span className="text-red-300">{phase.error}</span>
          ) : (
            <span>
              {totalFindings} deterministic finding
              {totalFindings === 1 ? "" : "s"}
              {totals.banditFindingsCount !== undefined ||
              totals.eslintSecurityFindingsCount !== undefined
                ? " (Bandit + ESLint security)"
                : ""}
              {totals.reviewerApproved === true
                ? " · reviewer approved — SAST is authoritative"
                : ""}
            </span>
          )
        }
        action={
          <label className="flex items-center gap-1 text-xs text-neutral-400">
            <span className="sr-only">Sort findings by</span>
            <select
              aria-label="Sort SAST findings by"
              value={sortKey}
              onChange={(e) => setSortKey(e.target.value as SortKey)}
              className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              {SORT_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  Sort: {opt.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-label={
                sortDesc
                  ? "Sort descending — click for ascending"
                  : "Sort ascending — click for descending"
              }
              onClick={() => setSortDesc((v) => !v)}
              className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-300 hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              {sortDesc ? "↓" : "↑"}
            </button>
          </label>
        }
      />

      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile label="Total findings" value={totalFindings} />
        <Tile
          label="Bandit"
          value={totals.banditFindingsCount ?? "—"}
        />
        <Tile
          label="ESLint security"
          value={totals.eslintSecurityFindingsCount ?? "—"}
        />
        <Tile
          label="Duration"
          value={formatDuration(phase.durationSeconds)}
        />
      </div>

      {phase.startedAt || phase.completedAt ? (
        <p className="mb-3 text-xs text-neutral-500">
          <span>Started: {formatTimestamp(phase.startedAt)}</span>
          <span className="mx-2">·</span>
          <span>Completed: {formatTimestamp(phase.completedAt)}</span>
        </p>
      ) : null}

      {totals.scannedFiles && totals.scannedFiles.length > 0 ? (
        <p className="mb-3 text-xs text-neutral-500">
          Scanned files:{" "}
          <span className="font-mono text-neutral-400">
            {totals.scannedFiles.join(", ")}
          </span>
        </p>
      ) : null}

      {sortedFindings.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {sortedFindings.map((f, i) => (
            <FindingRow
              key={`${f.file ?? ""}-${f.line ?? ""}-${f.rule_id ?? ""}-${i}`}
              finding={f}
            />
          ))}
        </ul>
      ) : phase.status === "skipped" ? (
        <p className="text-xs text-neutral-500">
          SAST was skipped (no diff was applied or no scannable files).
        </p>
      ) : phase.status === "pass" ? (
        <p className="text-xs text-emerald-300">
          ✓ No SAST findings — deterministic scanners passed clean.
        </p>
      ) : phase.status === "unknown" ? (
        <p className="text-xs text-neutral-500">
          No SAST results recorded for this validation run.
        </p>
      ) : null}

      {llmFindings.length > 0 ? (
        <div className="mt-4 rounded-md border border-dashed border-neutral-800 bg-neutral-900/60 p-3">
          <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            LLM reviewer findings (non-authoritative, provenance only)
          </h3>
          <p className="mt-1 text-xs text-neutral-500">
            deepseek-r1 is a first-line check, NOT authoritative for
            security (VAL-VALIDATE-006). Deterministic SAST above
            overrides any reviewer approval.
          </p>
          <ul className="mt-2 flex flex-col gap-1.5">
            {llmFindings.map((f, i) => (
              <FindingRow
                key={`llm-${f.file ?? ""}-${f.line ?? ""}-${f.rule_id ?? ""}-${i}`}
                finding={f}
              />
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function Tile({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2">
      <div className="text-[10px] font-medium uppercase tracking-wide text-neutral-500">
        {label}
      </div>
      <div className="mt-0.5 text-sm font-semibold tabular-nums text-neutral-200">
        {value}
      </div>
    </div>
  );
}

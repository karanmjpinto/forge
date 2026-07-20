"use client";

/**Scanner provenance summary for the audit dashboard (VAL-GOV-012).

Surfaces which scanner produced each validation finding — distinguishing
deterministic scanners (Bandit, ESLint security, Playwright) from the
LLM reviewer (deepseek-r1, non-authoritative for security). Aggregates
across recent validation results and links to the per-validation detail
view where the full per-finding provenance is shown
(VAL-VALIDATE-013/023/024).

The audit layer must record scanner provenance (LLM vs deterministic
SAST) and the UI must surface it (VAL-GOV-012). This component reads
the per-finding ``source`` / ``scanner`` field stored in
``validation_results.sast_results`` and ``qa_findings`` JSONB.
*/

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { listValidationResults, getValidationResult } from "@/lib/api";
import {
  extractLlmReviewerFindings,
  extractQaScenarios,
  extractSastFindings,
} from "@/lib/validation";
import type {
  SastFinding,
  ValidationResult,
  ValidationResultListItem,
} from "@/lib/types";

/**Canonical scanner buckets. Findings whose source matches one of
 * these prefixes are bucketed into the corresponding row. Anything
 * else falls into "other".*/
const SCANNER_BUCKETS: {
  key: string;
  label: string;
  matchers: string[];
  authoritative: boolean;
  description: string;
}[] = [
  {
    key: "bandit",
    label: "Bandit (Python SAST)",
    matchers: ["bandit"],
    authoritative: true,
    description: "Deterministic · authoritative for security",
  },
  {
    key: "eslint-security",
    label: "ESLint security (TS SAST)",
    matchers: ["eslint-security", "eslint_security", "eslint"],
    authoritative: true,
    description: "Deterministic · authoritative for security",
  },
  {
    key: "playwright",
    label: "Playwright QA",
    matchers: ["playwright"],
    authoritative: true,
    description: "Deterministic · browser-based QA",
  },
  {
    key: "llm-reviewer",
    label: "LLM reviewer (deepseek-r1)",
    matchers: ["llm-reviewer", "llm_reviewer", "deepseek-r1", "llm"],
    authoritative: false,
    description:
      "Non-authoritative · first-line check only, overridden by SAST",
  },
];

function bucketFor(source: string | undefined): string {
  const s = (source ?? "").toLowerCase();
  if (!s) return "other";
  for (const b of SCANNER_BUCKETS) {
    if (b.matchers.some((m) => s === m || s.startsWith(m))) return b.key;
  }
  return "other";
}

function aggregateFindings(results: ValidationResult[]) {
  const counts = new Map<string, number>();
  const perResult = new Map<
    string,
    { resultId: string; status: string; byScanner: Map<string, number> }
  >();

  for (const vr of results) {
    const byScanner = new Map<string, number>();
    const det = extractSastFindings(vr.sast_results);
    const llm = extractLlmReviewerFindings(vr.sast_results);
    const qa = extractQaScenarios(vr.qa_findings);

    for (const f of det) {
      const b = bucketFor((f as SastFinding).source ?? (f as SastFinding).scanner);
      counts.set(b, (counts.get(b) ?? 0) + 1);
      byScanner.set(b, (byScanner.get(b) ?? 0) + 1);
    }
    for (const f of llm) {
      const b = bucketFor((f as SastFinding).source ?? (f as SastFinding).scanner);
      counts.set(b, (counts.get(b) ?? 0) + 1);
      byScanner.set(b, (byScanner.get(b) ?? 0) + 1);
    }
    // Playwright QA scenarios — each scenario is one "finding" from the
    // playwright scanner.
    for (const scenario of qa) {
      const src =
        typeof scenario.source === "string"
          ? scenario.source
          : typeof scenario.scanner === "string"
            ? scenario.scanner
            : "playwright";
      const b = bucketFor(src);
      counts.set(b, (counts.get(b) ?? 0) + 1);
      byScanner.set(b, (byScanner.get(b) ?? 0) + 1);
    }

    perResult.set(vr.id, {
      resultId: vr.id,
      status: vr.status,
      byScanner,
    });
  }
  return { counts, perResult };
}

function ScannerRow({
  label,
  count,
  authoritative,
  description,
}: {
  label: string;
  count: number;
  authoritative: boolean;
  description: string;
}) {
  return (
    <li className="flex flex-wrap items-center gap-2 rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2">
      <span
        className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
          authoritative
            ? "bg-emerald-900 text-emerald-200 border border-emerald-700"
            : "bg-neutral-800 text-neutral-300 border border-neutral-700"
        }`}
        aria-label={authoritative ? "Authoritative" : "Non-authoritative"}
      >
        {authoritative ? "deterministic" : "non-authoritative"}
      </span>
      <span className="font-medium text-neutral-100">{label}</span>
      <span className="ml-auto rounded bg-neutral-800 px-2 py-0.5 font-mono text-sm tabular-nums text-orange-300">
        {count}
      </span>
      <span className="w-full text-[10px] text-neutral-500">{description}</span>
    </li>
  );
}

/**Scanner provenance summary component.

Fetches the most recent validation results and aggregates finding
counts per scanner source. Each row shows the scanner label, an
authoritative/non-authoritative badge, the finding count, and a short
description. Below the aggregate, a per-result breakdown table links to
the per-validation detail view.*/
export function ScannerProvenance() {
  const listQuery = useQuery<ValidationResultListItem[]>({
    queryKey: ["audit-scanner-provenance-list"],
    queryFn: () => listValidationResults({}),
  });

  // Fetch the full detail for the first 10 validation results so we can
  // read the per-finding scanner source. listValidationResults returns
  // only the compact list-item shape (no sast_results / qa_findings).
  const items = listQuery.data ?? [];
  const detailQuery = useQuery({
    queryKey: ["audit-scanner-provenance-details", items.slice(0, 10).map((i) => i.id)],
    queryFn: async () =>
      Promise.all(items.slice(0, 10).map((i) => getValidationResult(i.id))),
    enabled: items.length > 0,
  });

  const details = (detailQuery.data ?? []) as ValidationResult[];
  const { counts, perResult } = aggregateFindings(details);

  const totalFindings = Array.from(counts.values()).reduce((a, b) => a + b, 0);
  const error =
    (listQuery.error as Error | undefined)?.message ??
    (detailQuery.error as Error | undefined)?.message ??
    null;

  return (
    <section
      aria-label="Scanner provenance"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <h2 className="text-lg font-semibold">Scanner Provenance</h2>
      <p className="mt-1 text-sm text-neutral-500">
        Each validation finding records which scanner produced it
        (VAL-GOV-012). Deterministic scanners (Bandit, ESLint security,
        Playwright) are authoritative for security. The LLM reviewer
        (deepseek-r1) is a first-line check only and is overridden by
        deterministic SAST findings.
      </p>

      {error ? (
        <p
          role="alert"
          className="mt-3 rounded-md border border-red-800 bg-red-950/60 px-3 py-2 text-xs text-red-200"
        >
          {error}
        </p>
      ) : null}

      {listQuery.isLoading ? (
        <p className="mt-3 text-sm text-neutral-500">
          Loading validation results…
        </p>
      ) : items.length === 0 ? (
        <p className="mt-3 rounded-md border border-dashed border-neutral-800 bg-neutral-900/50 px-4 py-8 text-center text-sm text-neutral-500">
          No validation results yet. Scanner provenance will appear here
          once validation runs have executed.
        </p>
      ) : (
        <>
          <div className="mt-4">
            <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
              Aggregate finding counts across recent validation runs
            </h3>
            <ul className="mt-2 flex flex-col gap-1.5">
              {SCANNER_BUCKETS.map((b) => (
                <ScannerRow
                  key={b.key}
                  label={b.label}
                  count={counts.get(b.key) ?? 0}
                  authoritative={b.authoritative}
                  description={b.description}
                />
              ))}
              <ScannerRow
                label="Other / unknown"
                count={counts.get("other") ?? 0}
                authoritative={false}
                description="Findings with an unrecognised or missing scanner source"
              />
            </ul>
            <p className="mt-2 text-xs text-neutral-500">
              Total findings across {details.length} validation run
              {details.length === 1 ? "" : "s"}:{" "}
              <span className="font-mono tabular-nums text-neutral-300">
                {totalFindings}
              </span>
            </p>
          </div>

          <div className="mt-5">
            <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
              Per-result breakdown
            </h3>
            <ul className="mt-2 flex flex-col gap-1.5">
              {Array.from(perResult.values()).map((row) => {
                const entries = Array.from(row.byScanner.entries()).filter(
                  ([, n]) => n > 0,
                );
                return (
                  <li
                    key={row.resultId}
                    className="flex flex-wrap items-center gap-2 rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2"
                  >
                    <Link
                      href={`/validation/${row.resultId}`}
                      className="font-mono text-xs text-orange-300 hover:text-orange-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 rounded"
                    >
                      {row.resultId.slice(0, 8)}
                    </Link>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                        row.status === "pass"
                          ? "bg-emerald-900 text-emerald-200"
                          : "bg-red-900 text-red-200"
                      }`}
                    >
                      {row.status}
                    </span>
                    <span className="text-xs text-neutral-400">
                      {entries.length === 0
                        ? "no findings"
                        : entries
                            .map(([k, n]) => `${k}: ${n}`)
                            .join(" · ")}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        </>
      )}
    </section>
  );
}

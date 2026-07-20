"use client";

/**Test results section of the validation result detail view
 * (VAL-VALIDATE-013).
 *
 * Renders the unit/integration test totals (total / passed / failed),
 * the list of failing tests with their error messages and stack traces,
 * and the lint/typecheck findings (stored alongside the test phase in
 * ``forge/agents/validation.py``). Handles both the minimal older shape
 * ({status, error?}) and the full PhaseResult shape.
 */

import {
  extractLintFindings,
  extractTestFailures,
  formatDuration,
  formatTimestamp,
  normalisePhase,
  readTestTotals,
} from "@/lib/validation";
import { ValidationSectionHeader } from "./validation-status-badge";

function TotalsTile({
  label,
  value,
  tone,
}: {
  label: string;
  value: number | string;
  tone: "neutral" | "pass" | "fail";
}) {
  const toneClass =
    tone === "pass"
      ? "text-emerald-300"
      : tone === "fail"
        ? "text-red-300"
        : "text-neutral-200";
  return (
    <div className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2">
      <div className="text-[10px] font-medium uppercase tracking-wide text-neutral-500">
        {label}
      </div>
      <div className={`mt-0.5 text-lg font-semibold tabular-nums ${toneClass}`}>
        {value}
      </div>
    </div>
  );
}

export function ValidationTestResults({
  testResults,
}: {
  testResults: Record<string, unknown> | null;
}) {
  const phase = normalisePhase(testResults);
  const totals = readTestTotals(testResults);
  const failures = extractTestFailures(testResults);
  const lintFindings = extractLintFindings(testResults);

  const passed = totals.passed ?? 0;
  const failed = totals.failed ?? 0;
  const total = totals.total ?? passed + failed;

  return (
    <section
      aria-label="Test results"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <ValidationSectionHeader
        title="Tests"
        status={phase.status}
        summary={
          phase.error ? (
            <span className="text-red-300">{phase.error}</span>
          ) : undefined
        }
      />

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <TotalsTile label="Total" value={total} tone="neutral" />
        <TotalsTile label="Passed" value={passed} tone="pass" />
        <TotalsTile label="Failed" value={failed} tone="fail" />
        <TotalsTile
          label="Duration"
          value={formatDuration(phase.durationSeconds)}
          tone="neutral"
        />
      </div>

      {phase.startedAt || phase.completedAt ? (
        <p className="mt-2 text-xs text-neutral-500">
          <span>Started: {formatTimestamp(phase.startedAt)}</span>
          <span className="mx-2">·</span>
          <span>Completed: {formatTimestamp(phase.completedAt)}</span>
        </p>
      ) : null}

      {failures.length > 0 ? (
        <div className="mt-4">
          <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
            Failing tests ({failures.length})
          </h3>
          <ul className="flex flex-col gap-2">
            {failures.map((f, i) => {
              const name =
                (typeof f.name === "string" && f.name) ||
                (typeof f.test_name === "string" && f.test_name) ||
                `Failure ${i + 1}`;
              const error =
                (typeof f.error === "string" && f.error) ||
                (typeof f.message === "string" && f.message) ||
                null;
              const stack =
                typeof f.stack_trace === "string" ? f.stack_trace : null;
              return (
                <li
                  key={`${name}-${i}`}
                  className="rounded-md border border-red-900/60 bg-red-950/20 p-3"
                >
                  <div className="font-mono text-sm text-red-200">{name}</div>
                  {error ? (
                    <pre className="mt-1 whitespace-pre-wrap break-words text-xs text-red-300/90">
                      {error}
                    </pre>
                  ) : null}
                  {stack ? (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-xs text-red-400/80 hover:text-red-300">
                        Stack trace
                      </summary>
                      <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-neutral-950/60 p-2 text-xs text-neutral-400">
                        {stack}
                      </pre>
                    </details>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {lintFindings.length > 0 ? (
        <div className="mt-4">
          <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
            Lint / typecheck findings ({lintFindings.length})
          </h3>
          <ul className="flex flex-col gap-1.5">
            {lintFindings.map((f, i) => {
              const file = typeof f.file === "string" ? f.file : "";
              const line = typeof f.line === "number" ? f.line : null;
              const ruleId = typeof f.rule_id === "string" ? f.rule_id : "";
              const message = typeof f.message === "string" ? f.message : "";
              const severity =
                typeof f.severity === "string" ? f.severity : "";
              return (
                <li
                  key={`${file}-${line}-${ruleId}-${i}`}
                  className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    {severity ? (
                      <span className="rounded bg-neutral-700 px-1.5 py-0.5 text-[10px] uppercase text-neutral-200">
                        {severity}
                      </span>
                    ) : null}
                    {ruleId ? (
                      <span className="font-mono text-orange-300">{ruleId}</span>
                    ) : null}
                    <span className="font-mono text-neutral-400">
                      {file}
                      {line !== null ? `:${line}` : ""}
                    </span>
                  </div>
                  {message ? (
                    <div className="mt-1 text-neutral-300">{message}</div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {phase.status === "skipped" && !phase.error ? (
        <p className="mt-3 text-xs text-neutral-500">
          Tests were skipped (no diff was applied).
        </p>
      ) : null}

      {phase.status === "unknown" ? (
        <p className="mt-3 text-xs text-neutral-500">
          No test results recorded for this validation run.
        </p>
      ) : null}
    </section>
  );
}

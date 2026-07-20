"use client";

/**Playwright QA findings section of the validation result detail view
 * (VAL-VALIDATE-013, VAL-VALIDATE-024).
 *
 * Renders the QA scenario totals, per-scenario pass/fail status with
 * the steps executed, error details, and — when present — the
 * screenshot captured at the point of failure. Each failing scenario
 * shows its own screenshot (VAL-VALIDATE-024). Non-web-app Work Orders
 * surface a "not applicable" marker (VAL-VALIDATE-028).
 */

import { useState } from "react";
import {
  extractQaScenarios,
  formatDuration,
  formatTimestamp,
  normalisePhase,
  readQaTotals,
  resolveScreenshotSrc,
} from "@/lib/validation";
import type { QaScenario } from "@/lib/types";
import { ValidationSectionHeader } from "./validation-status-badge";

function ScenarioRow({ scenario, index }: { scenario: QaScenario; index: number }) {
  const [screenshotOpen, setScreenshotOpen] = useState(false);
  const name =
    typeof scenario.scenario === "string" ? scenario.scenario : `Scenario ${index + 1}`;
  const status =
    typeof scenario.status === "string" ? scenario.status : "unknown";
  const error =
    typeof scenario.error === "string" ? scenario.error : null;
  const steps = Array.isArray(scenario.steps) ? scenario.steps : [];
  const screenshotSrc = resolveScreenshotSrc(scenario.screenshot);
  const isFail = status === "fail";

  return (
    <li
      className={`rounded-md border px-3 py-2.5 ${
        isFail
          ? "border-red-900/60 bg-red-950/20"
          : "border-neutral-800 bg-neutral-900"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
            status === "pass"
              ? "bg-emerald-900 text-emerald-200 border border-emerald-700"
              : status === "fail"
                ? "bg-red-900 text-red-200 border border-red-700"
                : "bg-neutral-800 text-neutral-400 border border-neutral-700"
          }`}
          aria-label={`Scenario ${name} ${status}`}
        >
          {status === "pass" ? "✓ pass" : status === "fail" ? "✗ fail" : status}
        </span>
        <span className="font-mono text-sm text-neutral-200">{name}</span>
        {screenshotSrc ? (
          <button
            type="button"
            onClick={() => setScreenshotOpen((v) => !v)}
            aria-expanded={screenshotOpen}
            aria-controls={`screenshot-${index}`}
            className="ml-auto rounded-md border border-neutral-700 bg-neutral-900 px-2 py-0.5 text-xs text-orange-300 hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          >
            {screenshotOpen ? "Hide screenshot" : "View screenshot"}
          </button>
        ) : null}
      </div>

      {steps.length > 0 ? (
        <ol className="mt-2 flex flex-col gap-1">
          {steps.map((step, i) => {
            const action =
              typeof step.action === "string" ? step.action : `Step ${i + 1}`;
            const target =
              typeof step.target === "string" ? step.target : undefined;
            const result =
              typeof step.result === "string" ? step.result : undefined;
            const expected =
              typeof step.expected === "string" ? step.expected : undefined;
            const actual =
              typeof step.actual === "string" ? step.actual : undefined;
            const count = typeof step.count === "number" ? step.count : undefined;
            const selector =
              typeof step.selector === "string" ? step.selector : undefined;
            return (
              <li
                key={i}
                className="rounded bg-neutral-950/40 px-2 py-1 text-xs text-neutral-400"
              >
                <span className="font-mono text-neutral-300">{action}</span>
                {target ? <span className="mx-1">→ {target}</span> : null}
                {selector ? <span className="mx-1">selector: {selector}</span> : null}
                {count !== undefined ? (
                  <span className="mx-1">count: {count}</span>
                ) : null}
                {result ? <span className="mx-1">[{result}]</span> : null}
                {expected ? (
                  <span className="mx-1 text-neutral-500">
                    expected: {expected}
                  </span>
                ) : null}
                {actual ? (
                  <span className="mx-1 text-neutral-500">actual: {actual}</span>
                ) : null}
              </li>
            );
          })}
        </ol>
      ) : null}

      {error ? (
        <pre className="mt-2 whitespace-pre-wrap break-words rounded bg-neutral-950/60 p-2 text-xs text-red-300/90">
          {error}
        </pre>
      ) : null}

      {screenshotSrc ? (
        <div
          id={`screenshot-${index}`}
          className={screenshotOpen ? "mt-3" : "hidden"}
          aria-hidden={!screenshotOpen}
        >
          <div className="overflow-hidden rounded-md border border-neutral-800 bg-neutral-950">
            {/* Use a plain <img> instead of next/image: the screenshot src
             * is a base64 data URL or an arbitrary runtime path, neither of
             * which next/image optimises. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={screenshotSrc}
              alt={`Failure screenshot for scenario ${name}`}
              className="max-h-[480px] w-full object-contain"
            />
          </div>
          <a
            href={screenshotSrc}
            download={`screenshot-${name}.png`}
            className="mt-2 inline-flex items-center gap-1 text-xs text-orange-300 hover:underline focus:outline-none focus-visible:underline"
          >
            ↓ Download screenshot
          </a>
        </div>
      ) : isFail ? (
        <p className="mt-2 text-xs text-neutral-500">
          No screenshot captured for this failure.
        </p>
      ) : null}
    </li>
  );
}

export function ValidationQaFindings({
  qaFindings,
}: {
  qaFindings: Record<string, unknown> | null;
}) {
  const phase = normalisePhase(qaFindings);
  const totals = readQaTotals(qaFindings);
  const scenarios = extractQaScenarios(qaFindings);

  const passed = totals.passed ?? 0;
  const failed = totals.failed ?? 0;
  const total = totals.total ?? scenarios.length;

  return (
    <section
      aria-label="QA findings"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <ValidationSectionHeader
        title="QA findings (Playwright)"
        status={phase.status}
        summary={
          phase.error ? (
            <span className="text-red-300">{phase.error}</span>
          ) : undefined
        }
      />

      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile label="Scenarios" value={total} />
        <Tile label="Passed" value={passed} />
        <Tile label="Failed" value={failed} />
        <Tile label="Duration" value={formatDuration(phase.durationSeconds)} />
      </div>

      {phase.startedAt || phase.completedAt ? (
        <p className="mb-3 text-xs text-neutral-500">
          <span>Started: {formatTimestamp(phase.startedAt)}</span>
          <span className="mx-2">·</span>
          <span>Completed: {formatTimestamp(phase.completedAt)}</span>
        </p>
      ) : null}

      {scenarios.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {scenarios.map((s, i) => (
            <ScenarioRow key={`${s.scenario ?? ""}-${i}`} scenario={s} index={i} />
          ))}
        </ul>
      ) : phase.status === "skipped" ? (
        <p className="text-xs text-neutral-500">
          QA was skipped — Work Order target is not a web application
          (VAL-VALIDATE-028). Skipping QA does not cause validation to
          fail.
        </p>
      ) : phase.status === "pass" ? (
        <p className="text-xs text-emerald-300">
          ✓ All QA scenarios passed.
        </p>
      ) : phase.status === "unknown" ? (
        <p className="text-xs text-neutral-500">
          No QA results recorded for this validation run.
        </p>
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

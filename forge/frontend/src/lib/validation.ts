/**Helpers for normalising the two historical shapes of the
 * ``test_results`` / ``sast_results`` / ``qa_findings`` JSONB blobs
 * stored on ``validation_results`` rows.
 *
 * Shape A (older, minimal — emitted by the early "diff application
 * failed" path in ``forge/agents/validation.py``):
 *   { status, error? } | { status, findings: [] } | { status }
 *
 * Shape B (current — ``PhaseResult.to_dict()``):
 *   { status, started_at, completed_at, duration_seconds, details, error }
 *
 * The UI must render both shapes correctly. These helpers extract the
 * common fields (status, findings, failures, scenarios, timestamps,
 * duration, error) regardless of which shape was persisted.
 *
 * VAL-VALIDATE-013/014/022/023/024 — the validation results UI.
 */

import type {
  SastFinding,
  QaScenario,
  TestFailure,
  ValidationPhaseStatus,
} from "./types";

/**Phase blob shape (either historical shape).*/
type PhaseBlob = Record<string, unknown> | null | undefined;

/**Safely read a string field from a possibly-null object.*/
function readString(obj: Record<string, unknown> | null | undefined, key: string): string | undefined {
  if (!obj) return undefined;
  const v = obj[key];
  return typeof v === "string" ? v : undefined;
}

/**Safely read a number field from a possibly-null object.*/
function readNumber(obj: Record<string, unknown> | null | undefined, key: string): number | undefined {
  if (!obj) return undefined;
  const v = obj[key];
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

/**Safely read an array field cast to the requested element type.*/
function readArray<T>(obj: Record<string, unknown> | null | undefined, key: string): T[] {
  if (!obj) return [];
  const v = obj[key];
  if (!Array.isArray(v)) return [];
  return v as T[];
}

/**Safely read a nested object field.*/
function readObject(obj: Record<string, unknown> | null | undefined, key: string): Record<string, unknown> | null {
  if (!obj) return null;
  const v = obj[key];
  return v && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : null;
}

/**Normalised phase shape used by the UI.*/
export interface NormalisedPhase {
  status: ValidationPhaseStatus | "unknown";
  startedAt?: string;
  completedAt?: string;
  durationSeconds?: number;
  error?: string;
  /**The nested details object (Shape B only).*/
  details: Record<string, unknown> | null;
  /**The raw blob, for advanced rendering of unknown fields.*/
  raw: Record<string, unknown> | null;
}

/**Normalise a phase blob into the common shape.

Findings/failures/scenarios live in different locations between Shape A
and Shape B. This helper extracts only the common metadata; callers use
the dedicated ``extractSastFindings`` / ``extractTestFailures`` /
``extractQaScenarios`` helpers for the per-phase payload.*/
export function normalisePhase(blob: PhaseBlob): NormalisedPhase {
  if (!blob || typeof blob !== "object") {
    return { status: "unknown", details: null, raw: null };
  }
  const raw = blob as Record<string, unknown>;
  const status = readString(raw, "status") as ValidationPhaseStatus | "unknown" | undefined;
  const details = readObject(raw, "details");
  return {
    status: (status ?? "unknown") as NormalisedPhase["status"],
    startedAt: readString(raw, "started_at") ?? (details ? readString(details, "started_at") : undefined),
    completedAt: readString(raw, "completed_at") ?? (details ? readString(details, "completed_at") : undefined),
    durationSeconds: readNumber(raw, "duration_seconds") ?? (details ? readNumber(details, "duration_seconds") : undefined),
    error: readString(raw, "error") ?? (details ? readString(details, "error") : undefined),
    details,
    raw,
  };
}

/**Extract SAST findings from either shape.

Shape A: ``{ findings: [...] }`` at top level.
Shape B: ``{ details: { findings: [...] } }`` (deterministic scanners)
plus ``details.llm_reviewer_findings`` for provenance (VAL-GOV-012).*/
export function extractSastFindings(blob: PhaseBlob): SastFinding[] {
  if (!blob || typeof blob !== "object") return [];
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  const top = readArray<SastFinding>(raw, "findings");
  const nested = details ? readArray<SastFinding>(details, "findings") : [];
  return [...top, ...nested];
}

/**Extract LLM reviewer findings (provenance — non-authoritative).*/
export function extractLlmReviewerFindings(blob: PhaseBlob): SastFinding[] {
  if (!blob || typeof blob !== "object") return [];
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  if (!details) return [];
  return readArray<SastFinding>(details, "llm_reviewer_findings");
}

/**Extract test failures from either shape.

Shape A: ``{ failures: [...] }`` at top level.
Shape B: ``{ details: { failures: [...] } }``.*/
export function extractTestFailures(blob: PhaseBlob): TestFailure[] {
  if (!blob || typeof blob !== "object") return [];
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  const top = readArray<TestFailure>(raw, "failures");
  const nested = details ? readArray<TestFailure>(details, "failures") : [];
  return [...top, ...nested];
}

/**Extract lint findings (stored under details.findings in test_results
 * since lint runs as part of the test phase).*/
export function extractLintFindings(blob: PhaseBlob): SastFinding[] {
  if (!blob || typeof blob !== "object") return [];
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  if (!details) return [];
  return readArray<SastFinding>(details, "findings");
}

/**Extract QA scenarios from either shape.

Shape A: ``{ scenarios: [...] }`` at top level.
Shape B: ``{ details: { scenarios: [...] } }``.*/
export function extractQaScenarios(blob: PhaseBlob): QaScenario[] {
  if (!blob || typeof blob !== "object") return [];
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  const top = readArray<QaScenario>(raw, "scenarios");
  const nested = details ? readArray<QaScenario>(details, "scenarios") : [];
  return [...top, ...nested];
}

/**Read the test totals (total/passed/failed) from either shape.

Shape A: top-level fields.
Shape B: nested under ``details``.*/
export function readTestTotals(blob: PhaseBlob): {
  total?: number;
  passed?: number;
  failed?: number;
} {
  if (!blob || typeof blob !== "object") return {};
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  return {
    total: readNumber(raw, "total") ?? (details ? readNumber(details, "total") : undefined),
    passed: readNumber(raw, "passed") ?? (details ? readNumber(details, "passed") : undefined),
    failed: readNumber(raw, "failed") ?? (details ? readNumber(details, "failed") : undefined),
  };
}

/**Read the QA totals (total/passed/failed) from either shape.*/
export function readQaTotals(blob: PhaseBlob): {
  total?: number;
  passed?: number;
  failed?: number;
} {
  return readTestTotals(blob);
}

/**Read SAST totals (total_findings, bandit/eslint counts).*/
export function readSastTotals(blob: PhaseBlob): {
  totalFindings?: number;
  banditFindingsCount?: number;
  eslintSecurityFindingsCount?: number;
  reviewerApproved?: boolean;
  sastAuthoritative?: boolean;
  scannedFiles?: string[];
} {
  if (!blob || typeof blob !== "object") return {};
  const raw = blob as Record<string, unknown>;
  const details = readObject(raw, "details");
  const reviewerApprovedRaw = details ? details["reviewer_approved"] : undefined;
  const sastAuthoritativeRaw = details ? details["sast_authoritative"] : undefined;
  return {
    totalFindings: readNumber(raw, "total_findings") ?? (details ? readNumber(details, "total_findings") : undefined),
    banditFindingsCount: details ? readNumber(details, "bandit_findings_count") : undefined,
    eslintSecurityFindingsCount: details ? readNumber(details, "eslint_security_findings_count") : undefined,
    reviewerApproved: typeof reviewerApprovedRaw === "boolean" ? reviewerApprovedRaw : undefined,
    sastAuthoritative: typeof sastAuthoritativeRaw === "boolean" ? sastAuthoritativeRaw : undefined,
    scannedFiles: readArray<string>(details ?? {}, "scanned_files"),
  };
}

/**Severity rank used for sorting SAST findings by severity (VAL-VALIDATE-023).

Higher number = more severe. Unknown severities sort lowest.*/
export function severityRank(severity: string | undefined): number {
  const s = (severity ?? "").toLowerCase();
  if (s === "critical") return 5;
  if (s === "high") return 4;
  if (s === "medium") return 3;
  if (s === "moderate") return 3;
  if (s === "low") return 2;
  if (s === "info" || s === "informational") return 1;
  return 0;
}

/**Tailwind class bundle for a severity badge (VAL-VALIDATE-023).

Distinct colour per severity level: red=high, orange=medium, yellow=low,
neutral=unknown. Critical (if ever emitted) is a stronger red.*/
export function severityBadgeClass(severity: string | undefined): string {
  const s = (severity ?? "").toLowerCase();
  if (s === "critical")
    return "bg-red-700 text-red-50 border border-red-500";
  if (s === "high")
    return "bg-red-900 text-red-200 border border-red-700";
  if (s === "medium" || s === "moderate")
    return "bg-orange-900 text-orange-200 border border-orange-700";
  if (s === "low")
    return "bg-yellow-900 text-yellow-200 border border-yellow-700";
  if (s === "info" || s === "informational")
    return "bg-neutral-700 text-neutral-300 border border-neutral-600";
  return "bg-neutral-800 text-neutral-400 border border-neutral-700";
}

/**Phase status badge classes (VAL-VALIDATE-014 — clear pass/fail).*/
export function phaseStatusBadgeClass(
  status: ValidationPhaseStatus | "unknown",
): string {
  switch (status) {
    case "pass":
      return "bg-emerald-900 text-emerald-200 border border-emerald-700";
    case "fail":
      return "bg-red-900 text-red-200 border border-red-700";
    case "error":
      return "bg-red-950 text-red-300 border border-red-800";
    case "skipped":
      return "bg-neutral-800 text-neutral-400 border border-neutral-700";
    default:
      return "bg-neutral-800 text-neutral-400 border border-neutral-700";
  }
}

/**Overall validation status badge classes (VAL-VALIDATE-014).*/
export function overallStatusBadgeClass(status: string): string {
  if (status === "pass")
    return "bg-emerald-900 text-emerald-200 border border-emerald-700";
  if (status === "fail")
    return "bg-red-900 text-red-200 border border-red-700";
  return "bg-neutral-800 text-neutral-400 border border-neutral-700";
}

/**Format a timestamp for display; returns "—" if missing or invalid.*/
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

/**Format a duration in seconds as e.g. "1.23s" or "12.4s".*/
export function formatDuration(seconds: number | undefined): string {
  if (seconds === undefined || !Number.isFinite(seconds)) return "—";
  if (seconds < 60) return `${seconds.toFixed(2)}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds - m * 60;
  return `${m}m ${s.toFixed(0)}s`;
}

/**Resolve a screenshot value into a renderable image src.

Playwright may store screenshots as:
- a base64 data URL (``data:image/png;base64,...``)
- a relative file path (``/screenshots/foo.png``) — surfaced as-is so the
  browser resolves it against the app origin
- an absolute file path (``/tmp/...``) — returned as-is; the browser
  cannot resolve it, so callers should also render a download link

Returns ``null`` if no screenshot is present.*/
export function resolveScreenshotSrc(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  return trimmed;
}

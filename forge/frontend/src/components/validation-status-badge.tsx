/**Shared status badge component for the validation UI (VAL-VALIDATE-014).

Renders an unambiguous pass/fail indicator with a colour-coded background
and an icon glyph. Used for the overall validation status and for each
individual phase (tests, SAST, QA).*/

import {
  overallStatusBadgeClass,
  phaseStatusBadgeClass,
} from "@/lib/validation";

/**Overall validation status badge (pass / fail).*/
export function OverallStatusBadge({ status }: { status: string }) {
  const cls = overallStatusBadgeClass(status);
  const isPass = status === "pass";
  const icon = isPass ? "✓" : "✗";
  const label = isPass ? "Passed" : "Failed";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-sm font-semibold uppercase tracking-wide ${cls}`}
      role="status"
      aria-label={`Validation ${label}`}
    >
      <span aria-hidden className="text-base leading-none">
        {icon}
      </span>
      {label}
    </span>
  );
}

/**Phase status badge (pass / fail / skipped / error / unknown).*/
export function PhaseStatusBadge({
  status,
  label,
}: {
  status: string;
  label?: string;
}) {
  const cls = phaseStatusBadgeClass(
    status as Parameters<typeof phaseStatusBadgeClass>[0],
  );
  let icon = "?";
  if (status === "pass") icon = "✓";
  else if (status === "fail") icon = "✗";
  else if (status === "error") icon = "!";
  else if (status === "skipped") icon = "–";
  const display = label ?? status;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-xs font-medium uppercase tracking-wide ${cls}`}
      aria-label={`Phase ${display}`}
    >
      <span aria-hidden className="text-xs leading-none">
        {icon}
      </span>
      {display}
    </span>
  );
}

/**Section header for a validation phase (tests / SAST / QA).

Renders the section title, an optional phase status badge on the right,
and an optional summary line beneath the title.*/
export function ValidationSectionHeader({
  title,
  status,
  summary,
  action,
}: {
  title: string;
  status?: string;
  summary?: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
      <div className="flex flex-col gap-1">
        <h2 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
          {title}
        </h2>
        {summary ? (
          <div className="text-sm text-neutral-400">{summary}</div>
        ) : null}
      </div>
      <div className="flex items-center gap-2">
        {action}
        {status ? <PhaseStatusBadge status={status} /> : null}
      </div>
    </div>
  );
}

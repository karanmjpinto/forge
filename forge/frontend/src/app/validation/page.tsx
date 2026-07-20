import { ValidationResultList } from "@/components/validation-result-list";

export const metadata = { title: "Validation — Forge" };

/**Validation results dashboard (VAL-VALIDATE-022).
 *
 * Lists recent Validation Results with: agent run ID, feature node name,
 * overall status, test pass rate, SAST finding count, QA pass rate, and
 * timestamp. Filterable by status (pass/fail) and sortable by date
 * (newest/oldest first).
 *
 * Each row links to the per-result detail view at /validation/{id} which
 * shows test results, SAST findings (severity-coded, sortable), and QA
 * findings with failure screenshots (VAL-VALIDATE-013/014/023/024).
 */

export default function ValidationPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Validation</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Automated validation runs unit/integration tests, lint,
          typecheck, deterministic SAST (Bandit + ESLint security), and
          Playwright QA. Failures auto-generate follow-up Work Orders
          linked to the original Feature Node. SAST is authoritative over
          the LLM reviewer for security findings.
        </p>
      </div>
      <ValidationResultList />
    </div>
  );
}

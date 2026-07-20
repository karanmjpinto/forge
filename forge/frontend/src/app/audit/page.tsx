import { PendingApprovals } from "@/components/pending-approvals";
import { TraceVisualization } from "@/components/trace-visualization";
import { ScannerProvenance } from "@/components/scanner-provenance";

export const metadata = { title: "Audit — Forge" };

/**Audit dashboard (M6 — Governance & Audit Layer).

VAL-GOV-008: Approval gate management UI — view pending approvals,
approve/reject, configure gate rules (gate rule configuration lives on
the linked /settings page).
VAL-GOV-011: Trace visualization graph/timeline showing Requirement →
FeatureNode → WorkOrder → AgentRun → ValidationResult lineage.
VAL-GOV-012: Scanner provenance — surfaces which scanner (LLM vs
deterministic SAST) produced each finding.
*/
export default function AuditPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Audit</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Governance & audit layer. Trace any code change back to the
          originating PRD requirement, manage human approval gates, and
          inspect which scanner (LLM vs deterministic SAST) produced
          each validation finding.
        </p>
      </div>

      <PendingApprovals />
      <TraceVisualization />
      <ScannerProvenance />
    </div>
  );
}

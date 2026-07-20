import { ApprovalGateConfig } from "@/components/approval-gate-config";

export const metadata = { title: "Settings — Forge" };

/**Settings page — approval gate configuration (VAL-GOV-008 part 3).

Reached from the audit dashboard's "Configure gate rules →" link.
Toggles and creates approval gates per branch.
*/
export default function SettingsPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Approval gate configuration. Each gate protects a branch —
          when enabled with sign-off required, Work Order execution
          against that branch is blocked until a human approves.
        </p>
      </div>
      <ApprovalGateConfig />
    </div>
  );
}

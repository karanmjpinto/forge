"use client";

/**Approval gate configuration UI (VAL-GOV-008 part 3, VAL-GOV-007).

Lists every configured approval gate (one row per branch) and lets a
user toggle ``enabled`` and ``require_sign_off`` inline. Changes are
persisted via PUT /api/settings/approval-gates/{branch} (upsert). Each
change is recorded as an audit event with
action='gate_config_updated' on the backend (VAL-GOV-014).

A "new gate" form lets the user create a gate for a branch that has no
gate yet (e.g. ``release/*``).
*/

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import {
  listApprovalGates,
  upsertApprovalGate,
} from "@/lib/api";
import type { ApprovalGate } from "@/lib/types";
import { formatTimestamp } from "@/lib/validation";

const GATES_QUERY_KEY = ["approval-gates"];

function GateRow({
  gate,
  onSave,
  saving,
}: {
  gate: ApprovalGate;
  onSave: (payload: {
    branch: string;
    enabled: boolean;
    require_sign_off: boolean;
    updated_by: string;
  }) => void;
  saving: boolean;
}) {
  const [enabled, setEnabled] = useState(gate.enabled);
  const [requireSignOff, setRequireSignOff] = useState(gate.require_sign_off);
  const [updatedBy, setUpdatedBy] = useState(gate.updated_by);
  const dirty =
    enabled !== gate.enabled ||
    requireSignOff !== gate.require_sign_off ||
    updatedBy !== gate.updated_by;

  return (
    <li className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-3">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className="font-mono text-sm font-medium text-orange-300">
          {gate.branch}
        </span>
        {gate.enabled ? (
          <span className="rounded bg-emerald-900 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-emerald-200 border border-emerald-700">
            enabled
          </span>
        ) : (
          <span className="rounded bg-neutral-800 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-neutral-400 border border-neutral-700">
            disabled
          </span>
        )}
        {gate.require_sign_off ? (
          <span className="text-[10px] uppercase tracking-wide text-neutral-400">
            sign-off required
          </span>
        ) : null}
        <span className="ml-auto text-[10px] text-neutral-600">
          updated {formatTimestamp(gate.updated_at)} by {gate.updated_by}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-1.5 text-xs text-neutral-300">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
            className="h-4 w-4 rounded border-neutral-600 bg-neutral-900 text-orange-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          />
          <span>Enabled</span>
        </label>
        <label className="flex items-center gap-1.5 text-xs text-neutral-300">
          <input
            type="checkbox"
            checked={requireSignOff}
            onChange={(e) => setRequireSignOff(e.target.checked)}
            className="h-4 w-4 rounded border-neutral-600 bg-neutral-900 text-orange-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          />
          <span>Require human sign-off</span>
        </label>
        <label className="flex items-center gap-1 text-xs text-neutral-400">
          <span className="sr-only">Updated by (email)</span>
          <input
            type="email"
            aria-label="Updated by email"
            value={updatedBy}
            onChange={(e) => setUpdatedBy(e.target.value)}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          />
        </label>
        <button
          type="button"
          disabled={!dirty || saving || !updatedBy}
          onClick={() =>
            onSave({
              branch: gate.branch,
              enabled,
              require_sign_off: requireSignOff,
              updated_by: updatedBy,
            })
          }
          className="rounded-md bg-orange-500 px-3 py-1 text-xs font-medium text-white transition-colors hover:bg-orange-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {saving ? "Saving…" : "Save"}
        </button>
      </div>
      <p className="mt-2 text-[10px] text-neutral-600">
        When enabled with sign-off required, Work Order execution against{" "}
        <span className="font-mono">{gate.branch}</span> is blocked until a
        human calls <span className="font-mono">POST /api/work-orders/{"{id}"}/approve</span>.
        Each save records an audit event (action=gate_config_updated).
      </p>
    </li>
  );
}

/**Approval gate management interface. Lists existing gates and a form
 * to create a new gate for an unconfigured branch.*/
export function ApprovalGateConfig() {
  const queryClient = useQueryClient();
  const gatesQuery = useQuery<ApprovalGate[]>({
    queryKey: GATES_QUERY_KEY,
    queryFn: listApprovalGates,
  });

  const [newBranch, setNewBranch] = useState("");
  const [newActor, setNewActor] = useState("admin@forge.test");

  const upsertMutation = useMutation({
    mutationFn: (vars: {
      branch: string;
      enabled: boolean;
      require_sign_off: boolean;
      updated_by: string;
    }) => upsertApprovalGate(vars.branch, vars),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: GATES_QUERY_KEY });
    },
  });

  const gates = gatesQuery.data ?? [];
  const existingBranches = new Set(gates.map((g) => g.branch));
  const error =
    (gatesQuery.error as Error | undefined)?.message ??
    upsertMutation.error?.message ??
    null;

  const canCreate =
    newBranch.trim().length > 0 &&
    !existingBranches.has(newBranch.trim()) &&
    newActor.trim().length > 0 &&
    !upsertMutation.isPending;

  return (
    <section
      aria-label="Approval gate configuration"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <h2 className="text-lg font-semibold">Approval Gates</h2>
      <p className="mt-1 text-sm text-neutral-500">
        Configure which branches require human sign-off before a Work
        Order can execute against them (VAL-GOV-007). When a gate is
        enabled with sign-off required, execution is blocked with HTTP
        403 until a human approves the Work Order via{" "}
        <Link href="/audit" className="text-orange-300 hover:text-orange-200">the audit dashboard</Link>{" "}
        or the approve API.
      </p>

      {error ? (
        <p
          role="alert"
          className="mt-3 rounded-md border border-red-800 bg-red-950/60 px-3 py-2 text-xs text-red-200"
        >
          {error}
        </p>
      ) : null}

      <div className="mt-4">
        {gatesQuery.isLoading ? (
          <p className="text-sm text-neutral-500">Loading gate configuration…</p>
        ) : gates.length === 0 ? (
          <p className="rounded-md border border-dashed border-neutral-800 bg-neutral-900/50 px-4 py-8 text-center text-sm text-neutral-500">
            No approval gates configured yet. Create one below.
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {gates
              .slice()
              .sort((a, b) => a.branch.localeCompare(b.branch))
              .map((g) => (
                <GateRow
                  key={g.id}
                  gate={g}
                  onSave={(p) => upsertMutation.mutate(p)}
                  saving={
                    upsertMutation.isPending &&
                    upsertMutation.variables?.branch === g.branch
                  }
                />
              ))}
          </ul>
        )}
      </div>

      <div className="mt-5 rounded-md border border-dashed border-neutral-800 bg-neutral-900/60 p-3">
        <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
          Create a new gate
        </h3>
        <div className="mt-2 flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-neutral-400">
            <span className="font-medium uppercase tracking-wide">Branch</span>
            <input
              type="text"
              aria-label="Branch name for new gate"
              value={newBranch}
              onChange={(e) => setNewBranch(e.target.value)}
              placeholder="e.g. release/*"
              className="min-w-[14rem] rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-neutral-400">
            <span className="font-medium uppercase tracking-wide">Updated by</span>
            <input
              type="email"
              aria-label="Updated by email"
              value={newActor}
              onChange={(e) => setNewActor(e.target.value)}
              className="rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            />
          </label>
          <button
            type="button"
            disabled={!canCreate}
            onClick={() => {
              upsertMutation.mutate({
                branch: newBranch.trim(),
                enabled: true,
                require_sign_off: true,
                updated_by: newActor.trim(),
              });
              setNewBranch("");
            }}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-xs font-medium text-neutral-200 hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {upsertMutation.isPending ? "Creating…" : "Create gate (enabled, sign-off required)"}
          </button>
        </div>
        {newBranch && existingBranches.has(newBranch.trim()) ? (
          <p className="mt-2 text-[10px] text-yellow-300">
            {`A gate for ${newBranch.trim()} already exists — edit it above.`}
          </p>
        ) : null}
      </div>
    </section>
  );
}

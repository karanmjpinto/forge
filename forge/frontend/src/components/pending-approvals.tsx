"use client";

/**Pending approvals section of the audit dashboard (VAL-GOV-008).

Lists Work Orders in ``pending`` status that are blocked by an enabled
approval gate, with Approve and Reject buttons. Approving calls
POST /api/work-orders/{id}/approve (records an audit event with
action='gate_approved'); rejecting transitions the Work Order to
``failed`` via PATCH /api/work-orders/{id}/status (records a
status_changed audit event).

The audit dashboard renders this section so a user can view pending
approvals and approve/reject them inline. Gate rule configuration lives
on the /settings page (VAL-GOV-008 part 3).
*/

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import {
  approveWorkOrder,
  listApprovalGates,
  listWorkOrders,
  rejectWorkOrder,
} from "@/lib/api";
import type { WorkOrderListItem } from "@/lib/types";
import { formatTimestamp } from "@/lib/validation";

const PENDING_QUERY_KEY = ["audit-pending-approvals"];
const GATES_QUERY_KEY = ["audit-approval-gates"];

function PendingRow({
  wo,
  gatesEnabled,
  onApprove,
  onReject,
  approving,
  rejecting,
}: {
  wo: WorkOrderListItem;
  gatesEnabled: boolean;
  onApprove: (actor: string) => void;
  onReject: (actor: string) => void;
  approving: boolean;
  rejecting: boolean;
}) {
  const [actor, setActor] = useState("admin@forge.test");
  const blocked = gatesEnabled;
  return (
    <li className="rounded-md border border-neutral-800 bg-neutral-900 px-3 py-3">
      <div className="flex flex-wrap items-baseline gap-2">
        <Link
          href={`/work-orders/${wo.id}`}
          className="font-medium text-neutral-100 hover:text-orange-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 rounded"
        >
          {wo.title}
        </Link>
        <span className="rounded bg-yellow-900 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-yellow-200 border border-yellow-700">
          {wo.status}
        </span>
        {blocked ? (
          <span className="text-[10px] uppercase tracking-wide text-orange-300">
            gate: blocked
          </span>
        ) : null}
      </div>
      <div className="mt-1 text-xs text-neutral-500">
        <span className="font-mono">{wo.id.slice(0, 8)}</span>
        <span className="mx-2">·</span>
        <span>created {formatTimestamp(wo.created_at)}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1 text-xs text-neutral-400">
          <span className="sr-only">Approver email</span>
          <input
            type="email"
            aria-label="Approver email"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
            className="rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
          />
        </label>
        <button
          type="button"
          disabled={approving || !actor}
          onClick={() => onApprove(actor)}
          className="rounded-md bg-emerald-700 px-3 py-1 text-xs font-medium text-white transition-colors hover:bg-emerald-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {approving ? "Approving…" : "Approve"}
        </button>
        <button
          type="button"
          disabled={rejecting || !actor}
          onClick={() => onReject(actor)}
          className="rounded-md border border-red-800 bg-neutral-900 px-3 py-1 text-xs font-medium text-red-300 transition-colors hover:bg-red-950 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {rejecting ? "Rejecting…" : "Reject"}
        </button>
      </div>
    </li>
  );
}

/**Pending approvals list with inline approve/reject controls.*/
export function PendingApprovals() {
  const queryClient = useQueryClient();

  const pendingQuery = useQuery<WorkOrderListItem[]>({
    queryKey: PENDING_QUERY_KEY,
    queryFn: () => listWorkOrders({ status: "pending" }),
  });

  const gatesQuery = useQuery({
    queryKey: GATES_QUERY_KEY,
    queryFn: listApprovalGates,
  });

  const gatesEnabled =
    (gatesQuery.data ?? []).some((g) => g.enabled && g.require_sign_off);

  const approveMutation = useMutation({
    mutationFn: ({
      woId,
      actor,
    }: {
      woId: string;
      actor: string;
    }) => approveWorkOrder(woId, { actor, branch: "main" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PENDING_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["work-orders"] });
    },
  });

  const rejectMutation = useMutation({
    mutationFn: ({
      woId,
      actor,
    }: {
      woId: string;
      actor: string;
    }) => rejectWorkOrder(woId, actor),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PENDING_QUERY_KEY });
      void queryClient.invalidateQueries({ queryKey: ["work-orders"] });
    },
  });

  const pending = pendingQuery.data ?? [];
  const error =
    (pendingQuery.error as Error | undefined)?.message ??
    (gatesQuery.error as Error | undefined)?.message ??
    approveMutation.error?.message ??
    rejectMutation.error?.message ??
    null;

  return (
    <section
      aria-label="Pending approvals"
      className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold">Pending Approvals</h2>
        <Link
          href="/settings"
          className="text-xs text-orange-300 hover:text-orange-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 rounded"
        >
          Configure gate rules →
        </Link>
      </div>
      <p className="mt-1 text-sm text-neutral-500">
        Work Orders in <span className="font-mono">pending</span> status.
        {gatesEnabled ? (
          <span className="text-orange-300">
            {" "}
            An approval gate is enabled — execution against main is
            blocked until a human signs off.
          </span>
        ) : (
          <span>
            {" "}
            No approval gate is currently enabled for any branch.
          </span>
        )}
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
        {pendingQuery.isLoading ? (
          <p className="text-sm text-neutral-500">Loading pending Work Orders…</p>
        ) : pending.length === 0 ? (
          <p className="rounded-md border border-dashed border-neutral-800 bg-neutral-900/50 px-4 py-8 text-center text-sm text-neutral-500">
            No Work Orders are currently pending approval.
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {pending.map((wo) => (
              <PendingRow
                key={wo.id}
                wo={wo}
                gatesEnabled={gatesEnabled}
                onApprove={(actor) =>
                  approveMutation.mutate({ woId: wo.id, actor })
                }
                onReject={(actor) =>
                  rejectMutation.mutate({ woId: wo.id, actor })
                }
                approving={
                  approveMutation.isPending &&
                  approveMutation.variables?.woId === wo.id
                }
                rejecting={
                  rejectMutation.isPending &&
                  rejectMutation.variables?.woId === wo.id
                }
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export { PENDING_QUERY_KEY, GATES_QUERY_KEY };

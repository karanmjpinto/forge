/**Forge API client. Thin wrapper around fetch with typed responses.

The API runs on port 3100 (see services.yaml / architecture.md). CORS is
configured on the backend to allow the frontend origin (port 3101).
*/

import type {
  AgentRun,
  AgentRunListItem,
  ApprovalGate,
  ApprovalGateUpsert,
  ApprovalRequest,
  ApprovalResponse,
  AuditEvent,
  ExtractRequest,
  ExtractResponse,
  FeatureNode,
  FeatureNodeListItem,
  Requirement,
  RequirementCreateInput,
  RequirementListItem,
  RequirementUpdateInput,
  TaskTrackingCounts,
  TaskTrackingEntry,
  TaskTrackingEntityType,
  TraceResponse,
  ValidationResult,
  ValidationResultListItem,
  WorkOrder,
  WorkOrderApproveInput,
  WorkOrderListItem,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:3100";

export class ApiClientError extends Error {
  status: number;
  body: unknown;
  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.body = body;
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      body = await res.text();
    }
    throw new ApiClientError(`API ${res.status}`, res.status, body);
  }
  return (await res.json()) as T;
}

/**List non-archived requirements (paginated). Returns items + total count.*/
export async function listRequirements(
  limit = 20,
  offset = 0,
): Promise<{ items: RequirementListItem[]; total: number }> {
  const res = await fetch(
    `${API_BASE}/api/requirements?limit=${limit}&offset=${offset}`,
    { cache: "no-store" },
  );
  const items = await handle<RequirementListItem[]>(res);
  const total = Number(res.headers.get("X-Total-Count") ?? items.length);
  return { items, total };
}

/**Retrieve a single requirement by id (includes archived).*/
export async function getRequirement(id: string): Promise<Requirement> {
  const res = await fetch(`${API_BASE}/api/requirements/${id}`, {
    cache: "no-store",
  });
  return handle<Requirement>(res);
}

/**Create a new requirement (status=draft, version=1).*/
export async function createRequirement(
  input: RequirementCreateInput,
): Promise<Requirement> {
  const res = await fetch(`${API_BASE}/api/requirements`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<Requirement>(res);
}

/**Partially update a requirement (version increments).*/
export async function updateRequirement(
  id: string,
  input: RequirementUpdateInput,
): Promise<Requirement> {
  const res = await fetch(`${API_BASE}/api/requirements/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<Requirement>(res);
}

/**Soft-delete (archive) a requirement. Idempotent.*/
export async function archiveRequirement(
  id: string,
  actor?: string,
): Promise<{ id: string; status: string; archived: boolean }> {
  const url = new URL(`${API_BASE}/api/requirements/${id}`);
  if (actor) url.searchParams.set("actor", actor);
  const res = await fetch(url.toString(), { method: "DELETE" });
  return handle(res);
}

// ---------------------------------------------------------------------------
// Feature Nodes (Blueprint Engine — M2)
// ---------------------------------------------------------------------------

/**List feature nodes, optionally filtered by requirement_id or status.*/
export async function listFeatureNodes(params: {
  requirementId?: string;
  status?: string;
} = {}): Promise<FeatureNodeListItem[]> {
  const url = new URL(`${API_BASE}/api/feature-nodes`);
  if (params.requirementId)
    url.searchParams.set("requirement_id", params.requirementId);
  if (params.status) url.searchParams.set("status", params.status);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<FeatureNodeListItem[]>(res);
}

/**Retrieve a single feature node by id (full detail).*/
export async function getFeatureNode(id: string): Promise<FeatureNode> {
  const res = await fetch(`${API_BASE}/api/feature-nodes/${id}`, {
    cache: "no-store",
  });
  return handle<FeatureNode>(res);
}

/**Partially update a Feature Node (M7 collaboration). Only provided
 * fields are updated; an audit event is logged with the changed fields.
 * Used by the collaborative architectural-notes editor to persist
 * Yjs-edited content back to the canonical Forge record.
 */
export async function updateFeatureNode(
  id: string,
  input: {
    name?: string;
    description?: string;
    architectural_notes?: string;
    actor?: string;
  },
): Promise<FeatureNode> {
  const res = await fetch(`${API_BASE}/api/feature-nodes/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<FeatureNode>(res);
}

/**Trigger LLM extraction of a Feature Node tree from an approved PRD.

Returns a thread_id used to approve or reject the proposed tree via
/approve or /reject endpoints. The workflow pauses at a LangGraph
interrupt() for human-in-the-loop approval (VAL-BLUEPRINT-011).*/
export async function extractFeatureNodes(
  input: ExtractRequest,
): Promise<ExtractResponse> {
  const res = await fetch(`${API_BASE}/api/feature-nodes/extract`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<ExtractResponse>(res);
}

/**Approve a proposed Feature Node tree (commits nodes to Postgres with
status='approved', approved_by, approved_at). VAL-BLUEPRINT-005/016.*/
export async function approveFeatureNodes(
  input: ApprovalRequest,
): Promise<ApprovalResponse> {
  const res = await fetch(`${API_BASE}/api/feature-nodes/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<ApprovalResponse>(res);
}

/**Reject a proposed Feature Node tree. Allows re-generation via /extract
without overwriting rejected nodes. VAL-BLUEPRINT-004/006.*/
export async function rejectFeatureNodes(
  input: ApprovalRequest,
): Promise<ApprovalResponse> {
  const res = await fetch(`${API_BASE}/api/feature-nodes/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return handle<ApprovalResponse>(res);
}

// ---------------------------------------------------------------------------
// Work Orders (Work Order Generator — M3)
// ---------------------------------------------------------------------------

/**List Work Orders, optionally filtered by feature_node_id or status
 * (VAL-WORKORDER-005, VAL-WORKORDER-022).*/
export async function listWorkOrders(params: {
  featureNodeId?: string;
  status?: string;
} = {}): Promise<WorkOrderListItem[]> {
  const url = new URL(`${API_BASE}/api/work-orders`);
  if (params.featureNodeId)
    url.searchParams.set("feature_node_id", params.featureNodeId);
  if (params.status) url.searchParams.set("status", params.status);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<WorkOrderListItem[]>(res);
}

/**Retrieve a single Work Order with full details (VAL-WORKORDER-006).*/
export async function getWorkOrder(id: string): Promise<WorkOrder> {
  const res = await fetch(`${API_BASE}/api/work-orders/${id}`, {
    cache: "no-store",
  });
  return handle<WorkOrder>(res);
}

// ---------------------------------------------------------------------------
// Task Tracking (Huly fallback mirror — M3)
// ---------------------------------------------------------------------------

/**List task_tracking entries from the Huly fallback mirror
 * (VAL-CROSS-032). Pass `entityType` to filter to epics
 * (feature_node) or tasks (work_order).*/
export async function listTaskTracking(params: {
  entityType?: TaskTrackingEntityType;
  status?: string;
} = {}): Promise<TaskTrackingEntry[]> {
  const url = new URL(`${API_BASE}/api/task-tracking`);
  if (params.entityType)
    url.searchParams.set("entity_type", params.entityType);
  if (params.status) url.searchParams.set("status", params.status);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<TaskTrackingEntry[]>(res);
}

/**Retrieve a single task_tracking entry by id.*/
export async function getTaskTrackingEntry(
  id: string,
): Promise<TaskTrackingEntry> {
  const res = await fetch(`${API_BASE}/api/task-tracking/${id}`, {
    cache: "no-store",
  });
  return handle<TaskTrackingEntry>(res);
}

/**Compare entity counts between Forge Postgres and the mirror
 * (VAL-CROSS-031).*/
export async function getTaskTrackingCounts(): Promise<TaskTrackingCounts> {
  const res = await fetch(`${API_BASE}/api/task-tracking/counts`, {
    cache: "no-store",
  });
  return handle<TaskTrackingCounts>(res);
}

// ---------------------------------------------------------------------------
// Agent Runs (Multi-Agent Execution — M4)
// ---------------------------------------------------------------------------

/**List Agent Runs, optionally filtered by work_order_id or status
 * (VAL-EXEC-012). Ordered by started_at descending.*/
export async function listAgentRuns(params: {
  workOrderId?: string;
  status?: string;
} = {}): Promise<AgentRunListItem[]> {
  const url = new URL(`${API_BASE}/api/agent-runs`);
  if (params.workOrderId)
    url.searchParams.set("work_order_id", params.workOrderId);
  if (params.status) url.searchParams.set("status", params.status);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<AgentRunListItem[]>(res);
}

/**Retrieve a single Agent Run with full details (VAL-EXEC-012/013/014).
 * Includes diff, cost, duration, model routing, and gitleaks status.*/
export async function getAgentRun(id: string): Promise<AgentRun> {
  const res = await fetch(`${API_BASE}/api/agent-runs/${id}`, {
    cache: "no-store",
  });
  return handle<AgentRun>(res);
}

// ---------------------------------------------------------------------------
// Audit Events (read-only)
// ---------------------------------------------------------------------------

/**List audit events, optionally filtered by entity_type / entity_id.*/
export async function listAuditEvents(params: {
  entityType?: string;
  entityId?: string;
  limit?: number;
  offset?: number;
} = {}): Promise<AuditEvent[]> {
  const url = new URL(`${API_BASE}/api/audit`);
  if (params.entityType) url.searchParams.set("entity_type", params.entityType);
  if (params.entityId) url.searchParams.set("entity_id", params.entityId);
  if (params.limit) url.searchParams.set("limit", String(params.limit));
  if (params.offset) url.searchParams.set("offset", String(params.offset));
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<AuditEvent[]>(res);
}

// ---------------------------------------------------------------------------
// Validation Results (Validator / Feedback Loop — M5)
// ---------------------------------------------------------------------------

/**List Validation Results, optionally filtered by agent_run_id or
 * status (VAL-VALIDATE-022). Ordered by created_at descending.*/
export async function listValidationResults(params: {
  agentRunId?: string;
  status?: string;
} = {}): Promise<ValidationResultListItem[]> {
  const url = new URL(`${API_BASE}/api/validation-results`);
  if (params.agentRunId)
    url.searchParams.set("agent_run_id", params.agentRunId);
  if (params.status) url.searchParams.set("status", params.status);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<ValidationResultListItem[]>(res);
}

/**Retrieve a single Validation Result with full details
 * (VAL-VALIDATE-013/014/023/024). Includes ``test_results``,
 * ``sast_results``, ``qa_findings``, ``status``, and
 * ``follow_up_work_order_id``.*/
export async function getValidationResult(
  id: string,
): Promise<ValidationResult> {
  const res = await fetch(`${API_BASE}/api/validation-results/${id}`, {
    cache: "no-store",
  });
  return handle<ValidationResult>(res);
}

// ---------------------------------------------------------------------------
// Trace queries (M6 — Governance & Audit, VAL-GOV-001/002/003)
// ---------------------------------------------------------------------------

/**Full lineage from a Requirement (PRD) to validation results
 * (VAL-GOV-002). Returns Requirement → FeatureNodes → WorkOrders →
 * AgentRuns → ValidationResults plus audit events per hop.*/
export async function getTraceFromRequirement(
  requirementId: string,
): Promise<TraceResponse> {
  const res = await fetch(
    `${API_BASE}/api/trace/from-requirement/${requirementId}`,
    { cache: "no-store" },
  );
  return handle<TraceResponse>(res);
}

/**Reverse trace: AgentRun → WorkOrder → FeatureNode → Requirement
 * (VAL-GOV-001). Answers "which PRD requirement caused this?" in one
 * query.*/
export async function getTraceFromAgentRun(
  agentRunId: string,
): Promise<TraceResponse> {
  const res = await fetch(
    `${API_BASE}/api/trace/from-agent-run/${agentRunId}`,
    { cache: "no-store" },
  );
  return handle<TraceResponse>(res);
}

/**Reverse trace by commit hash (VAL-GOV-003). Returns 404 for an
 * unknown commit hash.*/
export async function getTraceByCommitHash(
  commitHash: string,
): Promise<TraceResponse> {
  const url = new URL(`${API_BASE}/api/trace`);
  url.searchParams.set("commit_hash", commitHash);
  const res = await fetch(url.toString(), { cache: "no-store" });
  return handle<TraceResponse>(res);
}

// ---------------------------------------------------------------------------
// Approval Gates (M6 — VAL-GOV-007/008)
// ---------------------------------------------------------------------------

/**List all approval gate configurations (VAL-GOV-007).*/
export async function listApprovalGates(): Promise<ApprovalGate[]> {
  const res = await fetch(`${API_BASE}/api/settings/approval-gates`, {
    cache: "no-store",
  });
  return handle<ApprovalGate[]>(res);
}

/**Upsert an approval gate config for a branch (VAL-GOV-007). Creates
 * the gate if it does not exist; updates it otherwise. The change is
 * recorded as an audit event (action='gate_config_updated').*/
export async function upsertApprovalGate(
  branch: string,
  payload: ApprovalGateUpsert,
): Promise<ApprovalGate> {
  const res = await fetch(
    `${API_BASE}/api/settings/approval-gates/${encodeURIComponent(branch)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  return handle<ApprovalGate>(res);
}

/**Record human sign-off on a Work Order for a protected branch
 * (VAL-GOV-007). Transitions the Work Order pending → approved and
 * records an audit event with action='gate_approved'.*/
export async function approveWorkOrder(
  workOrderId: string,
  payload: WorkOrderApproveInput,
): Promise<WorkOrder> {
  const res = await fetch(`${API_BASE}/api/work-orders/${workOrderId}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handle<WorkOrder>(res);
}

/**Reject a pending Work Order by transitioning it to ``failed``
 * (VAL-GOV-008). Records an audit event with action='status_changed'.
 * Used by the approval gate UI's reject button — there is no dedicated
 * /reject endpoint, so we use the validated status transition
 * pending → failed via PATCH /api/work-orders/{id}/status.*/
export async function rejectWorkOrder(
  workOrderId: string,
  actor: string,
): Promise<WorkOrder> {
  const res = await fetch(
    `${API_BASE}/api/work-orders/${workOrderId}/status`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "failed", actor }),
    },
  );
  return handle<WorkOrder>(res);
}

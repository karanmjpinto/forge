/**TypeScript types mirroring the Forge API Pydantic schemas.*/

export type RequirementStatus = "draft" | "approved" | "archived";

export interface StructuredFields {
  goals?: string[];
  non_goals?: string[];
  success_metrics?: string[];
  constraints?: string[];
  [key: string]: unknown;
}

export interface Requirement {
  id: string;
  title: string;
  content: string;
  structured_fields: StructuredFields | null;
  version: number;
  status: RequirementStatus;
  author: string;
  created_at: string;
  updated_at: string;
}

export interface RequirementListItem {
  id: string;
  title: string;
  status: RequirementStatus;
  author: string;
  created_at: string;
  updated_at: string;
}

export interface RequirementCreateInput {
  title: string;
  content: string;
  author: string;
  structured_fields?: StructuredFields;
}

export interface RequirementUpdateInput {
  title?: string;
  content?: string;
  structured_fields?: StructuredFields;
  status?: RequirementStatus;
  author?: string;
  actor?: string;
}

export interface ApiError {
  detail: string | Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Feature Nodes (Blueprint Engine — M2)
// ---------------------------------------------------------------------------

export type FeatureNodeStatus =
  | "proposed"
  | "approved"
  | "in_progress"
  | "done"
  | "rejected";

export interface FeatureNode {
  id: string;
  parent_id: string | null;
  requirement_id: string;
  name: string;
  description: string;
  architectural_notes: string | null;
  dependencies: string[] | null;
  status: string;
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
}

export interface FeatureNodeListItem {
  id: string;
  parent_id: string | null;
  requirement_id: string;
  name: string;
  status: string;
  created_at: string;
}

/**Flat node spec returned in an extraction response (temp IDs pre-approval).*/
export interface ProposedNodeSpec {
  temp_id: string;
  parent_temp_id?: string | null;
  name: string;
  description: string;
  architectural_notes?: string | null;
  dependencies?: string[];
  [key: string]: unknown;
}

export interface ExtractRequest {
  requirement_id: string;
}

export interface ExtractResponse {
  thread_id: string;
  status: string;
  proposed_tree: ProposedNodeSpec[];
  extraction_meta: Record<string, unknown>;
  error?: string | null;
}

export interface ApprovalRequest {
  thread_id: string;
  approver: string;
}

export interface ApprovalResponse {
  status: string;
  thread_id: string;
  committed_node_ids?: string[] | null;
  rejected_node_ids?: string[] | null;
  error?: string | null;
}

// ---------------------------------------------------------------------------
// Work Orders (Work Order Generator — M3)
// ---------------------------------------------------------------------------

export type WorkOrderStatus =
  | "pending"
  | "approved"
  | "assigned"
  | "in_progress"
  | "review"
  | "done"
  | "failed";

export interface WorkOrder {
  id: string;
  feature_node_id: string;
  title: string;
  implementation_plan: string;
  acceptance_criteria: string[] | null;
  files_to_touch: string[] | null;
  status: WorkOrderStatus;
  assigned_agent_run_id: string | null;
  created_at: string;
}

export interface WorkOrderListItem {
  id: string;
  feature_node_id: string;
  title: string;
  status: WorkOrderStatus;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Task Tracking (Huly fallback mirror — M3)
// ---------------------------------------------------------------------------

/**entity_type values stored in the task_tracking mirror table.
 * "feature_node" maps to a Huly epic; "work_order" maps to a Huly task.*/
export type TaskTrackingEntityType = "feature_node" | "work_order";

/**Kanban column keys. The task_tracking.status column is a free-form
 * string but the mirror sync writes one of these values. Unknown
 * statuses are bucketed into an "other" column at render time.*/
export type TaskTrackingStatus =
  | "todo"
  | "in_progress"
  | "review"
  | "done"
  | "blocked"
  | (string & {});

export interface TaskTrackingEntry {
  id: string;
  entity_type: TaskTrackingEntityType;
  entity_id: string;
  title: string;
  /**Huly equivalent: "epic" for feature_nodes, "task" for work_orders.*/
  huly_equivalent_field: string | null;
  huly_id: string | null;
  parent_huly_id: string | null;
  status: string;
  assignee: string | null;
  comments: unknown[] | null;
  created_at: string;
  updated_at: string;
}

/**Response from GET /api/task-tracking/counts (VAL-CROSS-031).*/
export interface TaskTrackingCounts {
  forge_approved_feature_nodes: number;
  forge_work_orders: number;
  mirror_epics: number;
  mirror_tasks: number;
  epics_match: boolean;
  tasks_match: boolean;
  mirror_target: string;
}

// ---------------------------------------------------------------------------
// Agent Runs (Multi-Agent Execution — M4)
// ---------------------------------------------------------------------------

/**Agent Run status lifecycle:
 * pending → running → success | failed
 * pending → blocked  (gitleaks pre-flight detected secrets)
 */
export type AgentRunStatus =
  | "pending"
  | "running"
  | "success"
  | "failed"
  | "blocked";

/**Gitleaks pre-flight scan status.*/
export type GitleaksStatus = "pass" | "fail" | "not_run" | null;

/**Full Agent Run entity (GET /api/agent-runs/{id}).*/
export interface AgentRun {
  id: string;
  work_order_id: string;
  orchestrator_model: string;
  worker_model: string;
  reviewer_model: string;
  diff: string | null;
  status: AgentRunStatus;
  cost: string | null;
  duration_seconds: number | null;
  temporal_workflow_id: string | null;
  gitleaks_status: GitleaksStatus;
  started_at: string | null;
  completed_at: string | null;
}

/**Compact list item (GET /api/agent-runs).*/
export interface AgentRunListItem {
  id: string;
  work_order_id: string;
  status: AgentRunStatus;
  gitleaks_status: GitleaksStatus;
  started_at: string | null;
  completed_at: string | null;
}

// ---------------------------------------------------------------------------
// Audit Events (read-only query surface)
// ---------------------------------------------------------------------------

export interface AuditEvent {
  id: number;
  entity_type: string;
  entity_id: string;
  action: string;
  actor: string;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

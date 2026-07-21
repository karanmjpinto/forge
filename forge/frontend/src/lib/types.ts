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
// Validation Results (Validator / Feedback Loop — M5)
// ---------------------------------------------------------------------------

/**Overall validation status: pass means every phase passed (or was
 * gracefully skipped); fail means at least one phase failed. Individual
 * phase statuses additionally use "skipped" and "error".*/
export type ValidationStatus = "pass" | "fail";

/**Phase status stored inside ``test_results`` / ``sast_results`` /
 * ``qa_findings`` JSONB blobs. Older validation rows persisted a minimal
 * shape ({status, error?} or {status, findings:[]}); newer rows use the
 * full ``PhaseResult.to_dict()`` shape with timestamps, duration, and a
 * nested ``details`` object. The UI normalises both shapes via helpers
 * in ``src/lib/validation.ts``.*/
export type ValidationPhaseStatus =
  | "pass"
  | "fail"
  | "skipped"
  | "error";

/**A single SAST finding (Bandit, ESLint security, or LLM reviewer
 * provenance). Shape mirrors the dict emitted by
 * ``forge/agents/validation.py`` `run_bandit_sast`` /
 * `run_eslint_security_sast`` / LLM reviewer aggregation.*/
export interface SastFinding {
  scanner?: string;
  source?: string;
  rule_id?: string;
  cwe?: string | null;
  severity?: string; // "high" | "medium" | "low" (free-form for safety)
  confidence?: string; // "high" | "medium" | "low"
  file?: string;
  line?: number;
  message?: string;
  [key: string]: unknown;
}

/**A single QA scenario result from Playwright.*/
export interface QaScenario {
  scenario?: string;
  status?: "pass" | "fail" | string;
  steps?: Array<Record<string, unknown>>;
  error?: string | null;
  /**Optional screenshot path or base64 data URL. Populated when
   * Playwright captures a screenshot on failure (VAL-VALIDATE-024).*/
  screenshot?: string | null;
  [key: string]: unknown;
}

/**A single test failure entry.*/
export interface TestFailure {
  name?: string;
  test_name?: string;
  error?: string;
  message?: string;
  stack_trace?: string;
  [key: string]: unknown;
}

/**The persisted Validation Result entity (GET /api/validation-results/{id}).
 *
 * The ``test_results`` / ``sast_results`` / ``qa_findings`` fields are
 * JSONB blobs with two historical shapes — see ``ValidationPhaseStatus``
 * docstring. The UI normalises via helpers in ``src/lib/validation.ts``.*/
export interface ValidationResult {
  id: string;
  agent_run_id: string;
  test_results: Record<string, unknown> | null;
  sast_results: Record<string, unknown> | null;
  qa_findings: Record<string, unknown> | null;
  status: ValidationStatus;
  follow_up_work_order_id: string | null;
  created_at: string;
}

/**Compact list item (GET /api/validation-results).*/
export interface ValidationResultListItem {
  id: string;
  agent_run_id: string;
  status: ValidationStatus;
  follow_up_work_order_id: string | null;
  created_at: string;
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

// ---------------------------------------------------------------------------
// Trace API (M6 — Governance & Audit, VAL-GOV-001/002/003)
// ---------------------------------------------------------------------------

export interface RequirementTraceOut {
  id: string;
  title: string;
  content: string;
  status: string;
  version: number;
  author: string;
  created_at: string;
  updated_at: string;
}

export interface FeatureNodeTraceOut {
  id: string;
  requirement_id: string;
  parent_id: string | null;
  name: string;
  description: string;
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
}

export interface WorkOrderTraceOut {
  id: string;
  feature_node_id: string;
  title: string;
  status: string;
  created_at: string;
}

export interface AgentRunTraceOut {
  id: string;
  work_order_id: string;
  status: string;
  gitleaks_status: string | null;
  cost: number | null;
  duration_seconds: number | null;
  temporal_workflow_id: string | null;
  diff: string | null;
  commit_hash: string | null;
  merged_at: string | null;
  merged_by: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface ValidationResultTraceOut {
  id: string;
  agent_run_id: string;
  status: string;
  follow_up_work_order_id: string | null;
  test_results: Record<string, unknown> | null;
  sast_results: Record<string, unknown> | null;
  qa_findings: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditEventTraceOut {
  id: number;
  entity_type: string;
  entity_id: string;
  action: string;
  actor: string;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface TraceHopAuditEvents {
  entity_type: string;
  entity_id: string;
  events: AuditEventTraceOut[];
}

export interface TraceResponse {
  requirement: RequirementTraceOut;
  feature_nodes: FeatureNodeTraceOut[];
  work_orders: WorkOrderTraceOut[];
  agent_runs: AgentRunTraceOut[];
  validation_results: ValidationResultTraceOut[];
  audit_events: TraceHopAuditEvents[];
  commit_hash: string | null;
  agent_run_id: string | null;
  requirement_id: string | null;
}

// ---------------------------------------------------------------------------
// Approval Gates (M6 — VAL-GOV-007/008)
// ---------------------------------------------------------------------------

export interface ApprovalGate {
  id: string;
  branch: string;
  enabled: boolean;
  require_sign_off: boolean;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface ApprovalGateUpsert {
  enabled: boolean;
  require_sign_off: boolean;
  updated_by: string;
}

/** POST /api/work-orders/{id}/approve body (VAL-GOV-007).*/
export interface WorkOrderApproveInput {
  actor: string;
  branch?: string;
  comment?: string | null;
}

// ---------------------------------------------------------------------------
// Comments (M7 — Multiplayer, VAL-COLLAB-005/006/011)
// ---------------------------------------------------------------------------

/**entity_type values for comment threads. Each node type (Requirement,
 * FeatureNode, WorkOrder) supports threaded comments anchored to its
 * UUID.*/

export type CommentEntityType =
  | "requirement"
  | "feature_node"
  | "work_order";

/**A threaded comment. Top-level comments have `parent_comment_id =
 * null`; replies point at their parent. The `replies` array is
 * populated when comments are fetched with `?threaded=true` (the
 * default).*/

export interface Comment {
  id: string;
  entity_type: CommentEntityType;
  entity_id: string;
  parent_comment_id: string | null;
  author: string;
  body: string;
  metadata: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  replies: Comment[];
}

/**POST /api/comments request body. `parent_comment_id` is omitted (or
 * null) for top-level comments and set to the parent comment's UUID
 * for threaded replies.*/

export interface CommentCreateInput {
  entity_type: CommentEntityType;
  entity_id: string;
  author: string;
  body: string;
  parent_comment_id?: string | null;
  metadata?: Record<string, unknown> | null;
}

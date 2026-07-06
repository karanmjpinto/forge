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

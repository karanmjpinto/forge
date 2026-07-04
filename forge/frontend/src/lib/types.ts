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

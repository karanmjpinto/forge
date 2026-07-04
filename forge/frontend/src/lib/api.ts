/**Forge API client. Thin wrapper around fetch with typed responses.

The API runs on port 3100 (see services.yaml / architecture.md). CORS is
configured on the backend to allow the frontend origin (port 3101).
*/

import type {
  Requirement,
  RequirementCreateInput,
  RequirementListItem,
  RequirementUpdateInput,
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

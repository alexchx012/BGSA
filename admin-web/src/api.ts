export type AdminSubject = {
  subject_id: string;
  project_limit: number;
  projects_created: number;
  status: "active" | "banned";
  created_at: string;
  access_key: { key_id: string; status: "active" | "paused" | "revoked" } | null;
};

export type AdminProject = {
  project_id: string;
  subject_id: string;
  created_at: string;
  updated_at: string;
  quote_status: "none" | "current" | "outdated";
  quote_rule_version: string | null;
  quote_total_fen: number | null;
};

export type AdminDiagnostic = {
  diagnostic_id: string;
  subject_id: string;
  project_id: string;
  operation_id: string;
  step_id: string;
  model_name: string;
  tool_name: string | null;
  step_status: "completed" | "committed" | "failed";
  project_version: number | null;
  round_number: number;
  elapsed_ms: number;
  error_code: string | null;
  created_at: string;
};

export type TrialPolicy = { enabled: boolean };
export type AccessKeyIssued = { key_id: string; access_key: string; status: string };
export type QuoteRuleVersion = {
  version: string;
  rules: Record<string, unknown>;
  published_by: string | null;
  published_at: string;
  source_version: string | null;
};
export type QuoteRuleState = {
  current_version: string;
  current_rules: Record<string, unknown>;
  draft_rules: Record<string, unknown>;
  draft_based_on_version: string;
  versions: QuoteRuleVersion[];
};
export type QuoteRulePreview = {
  current_version: string;
  example_count: number;
  previews: Array<{
    example_index: number;
    current_quote: { total_fen: number };
    draft_quote: { total_fen: number };
    difference_fen: number;
  }>;
};

export async function request<T>(path: string, token?: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  if (!response.ok) {
    let message = "请求失败，请稍后重试。";
    try {
      const payload = await response.json();
      message = payload.detail?.code ?? message;
    } catch {
      message = `HTTP ${response.status}`;
    }
    throw new Error(message);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export async function send<T>(
  path: string,
  method: "DELETE" | "POST" | "PUT" | "PATCH",
  token: string,
  body?: unknown,
): Promise<T> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  if (!response.ok) {
    let message = "请求失败，请稍后重试。";
    try {
      const payload = await response.json();
      message = payload.detail?.code ?? message;
    } catch {
      message = `HTTP ${response.status}`;
    }
    throw new Error(message);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

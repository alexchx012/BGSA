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
};

export type TrialPolicy = { enabled: boolean };
export type AccessKeyIssued = { key_id: string; access_key: string; status: string };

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
  method: "POST" | "PUT" | "PATCH",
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

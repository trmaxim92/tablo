import type { CitiesResponse, Direction, ScheduleResponse } from "./types";

export interface ScheduleRequest {
  city: string;
  location?: string;
  kind: string;
  direction?: Direction | null;
  date: string;
  limit?: number;
  signal?: AbortSignal;
}

async function extractError(response: Response): Promise<string> {
  let detail = "";
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      detail = body.detail;
    } else if (Array.isArray(body.detail) && body.detail.length > 0) {
      detail = "Некорректные параметры запроса";
    }
  } catch {
    // Тело ответа может быть не JSON.
  }
  return detail || `Сервер ответил ошибкой ${response.status}`;
}

export async function fetchCatalog(signal?: AbortSignal): Promise<CitiesResponse> {
  const response = await fetch("/api/web/catalog", {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return (await response.json()) as CitiesResponse;
}

export async function fetchSchedule(request: ScheduleRequest): Promise<ScheduleResponse> {
  const params = new URLSearchParams({
    city: request.city,
    kind: request.kind,
    date: request.date,
    limit: String(request.limit ?? 500),
  });
  if (request.location) {
    params.set("location", request.location);
  }
  if (request.direction) {
    params.set("direction", request.direction);
  }

  const response = await fetch(`/api/web/schedule?${params.toString()}`, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal: request.signal,
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return (await response.json()) as ScheduleResponse;
}

export interface AdminApiKey {
  id: number;
  name: string;
  key_prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  active: boolean;
}

export interface AdminLoginResponse {
  token: string;
  expires_at: string;
}

export async function adminLogin(password: string): Promise<AdminLoginResponse> {
  const response = await fetch("/api/admin/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ password }),
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return (await response.json()) as AdminLoginResponse;
}

async function adminRequest<T>(token: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${token}`,
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function fetchAdminKeys(token: string): Promise<AdminApiKey[]> {
  const body = await adminRequest<{ keys: AdminApiKey[] }>(token, "/api/admin/keys");
  return body.keys;
}

export async function createAdminKey(
  token: string,
  name: string,
): Promise<{ key: string; api_key: AdminApiKey }> {
  return adminRequest<{ key: string; api_key: AdminApiKey }>(token, "/api/admin/keys", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
}

export async function revokeAdminKey(token: string, id: number): Promise<void> {
  await adminRequest<void>(token, `/api/admin/keys/${id}`, { method: "DELETE" });
}

export function openScheduleStream(city: string, kind: string): EventSource {
  const params = new URLSearchParams({ city, kind });
  return new EventSource(`/api/web/stream?${params.toString()}`);
}

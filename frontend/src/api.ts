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

export interface SurgeTariff {
  name: string;
  min_cost: number;
  total: number;
}

export interface SurgePeak {
  lat: number;
  lon: number;
  value: number;
  min: number;
  max: number;
  distance_km: number;
  bearing: string;
  address?: string;
}

export interface SurgeZone {
  lat: number;
  lon: number;
  value: number;
}

export interface SurgeAirport {
  location_id: string;
  name: string;
  lat: number;
  lon: number;
  here: number;
  avg: number;
  max: number;
  rubles: boolean;
  distance_km: number;
  bearing: string;
}

export interface SurgeTrend {
  available: boolean;
  samples: number;
  minutes?: number;
  change_30m?: number;
  change_pct?: number;
  forecast_30m?: number;
  direction?: "up" | "down" | "flat";
}

export interface SurgeCitySummary {
  available: boolean;
  reason?: string;
  city_id?: string;
  city_name?: string;
  lat?: number;
  lon?: number;
  here?: number;
  avg?: number;
  min?: number;
  max?: number;
  median?: number;
  rubles?: boolean;
  legend?: string;
  tariffs?: SurgeTariff[];
  trend?: SurgeTrend;
}

export interface SurgeCityCompare {
  city_id: string;
  city_name: string;
  here: number;
  avg: number;
  max: number;
  rubles: boolean;
  legend: string;
}

export interface GeoCity {
  city_id: string;
  city_name: string;
  lat: number;
  lon: number;
  distance_km: number;
  schedule_supported: boolean;
  surge_supported: boolean;
}

export interface SurgeOverview {
  available: boolean;
  reason?: string;
  city_id?: string;
  city_name?: string;
  lat?: number;
  lon?: number;
  radius_km?: number;
  rubles?: boolean;
  legend?: string;
  legend_min?: number;
  legend_max?: number;
  here?: number;
  avg?: number;
  min?: number;
  median?: number;
  max?: number;
  tariffs?: SurgeTariff[];
  peaks?: SurgePeak[];
  zones?: SurgeZone[];
  airports?: SurgeAirport[];
  trend?: SurgeTrend;
  cities?: SurgeCityCompare[];
  selected_point?: { lat: number; lon: number; custom: boolean };
}

export async function fetchGeoCity(
  lat: number,
  lon: number,
): Promise<GeoCity> {
  const params = new URLSearchParams({ lat: String(lat), lon: String(lon) });
  const response = await fetch(`/api/web/geo/city?${params.toString()}`, {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return (await response.json()) as GeoCity;
}

export async function fetchSurgeCity(
  city: string,
  signal?: AbortSignal,
): Promise<SurgeCitySummary> {
  const params = new URLSearchParams({ city });
  const response = await fetch(`/api/web/surge/city?${params.toString()}`, {
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return (await response.json()) as SurgeCitySummary;
}

export async function fetchSurgeOverview(
  city: string,
  options: { lat?: number | null; lon?: number | null; radius?: number } = {},
  signal?: AbortSignal,
): Promise<SurgeOverview> {
  const params = new URLSearchParams({ city, radius: String(options.radius ?? 5) });
  if (typeof options.lat === "number" && typeof options.lon === "number") {
    params.set("lat", String(options.lat));
    params.set("lon", String(options.lon));
  }
  const response = await fetch(`/api/web/surge/overview?${params.toString()}`, {
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return (await response.json()) as SurgeOverview;
}

export function openScheduleStream(city: string, kind: string): EventSource {
  const params = new URLSearchParams({ city, kind });
  return new EventSource(`/api/web/stream?${params.toString()}`);
}

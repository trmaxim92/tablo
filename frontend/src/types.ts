export type Direction = "arrival" | "departure";

export type StatusCode =
  | "scheduled"
  | "check_in"
  | "check_in_closed"
  | "delayed"
  | "departed"
  | "landed"
  | "cancelled"
  | "unknown";

export interface AttendanceEstimate {
  min: number;
  max: number;
  expected: number;
  unit: string;
  scope: string;
  confidence: string;
  method: string;
}

export interface ScheduleItemDetails {
  flight_type?: string | null;
  codeshare_flights?: string[] | null;
  codeshare_airlines?: string[] | null;
  airline_en?: string | null;
  airport_en?: string | null;
  flight_number_original?: string | null;
  registration?: string | null;
  event_type?: string | null;
  event_format?: string | null;
  genres?: string[] | null;
  venue?: string | null;
  venue_address?: string | null;
  venue_url?: string | null;
  starts_at?: string | null;
  start_precision?: string | null;
  ends_at?: string | null;
  end_precision?: string | null;
  duration_minutes?: number | null;
  attendance_estimate?: AttendanceEstimate | null;
  passenger_estimate?: AttendanceEstimate | null;
  price_min?: number | null;
  rating?: number | null;
  reviews_count?: number | null;
  sessions_count?: number | null;
  detail_url?: string | null;
  [key: string]: unknown;
}

export interface ScheduleItem {
  uid: string;
  source_id: string;
  city_id: string;
  city_name: string;
  location_id: string;
  location_name: string;
  location_code: string;
  kind: string;
  direction: Direction | null;
  external_id: string;
  code: string;
  title: string;
  origin: string | null;
  destination: string | null;
  place: string | null;
  planned_at: string;
  planned_date: string;
  actual_at: string | null;
  status: StatusCode;
  status_label: string;
  status_raw: string | null;
  gate: string | null;
  desk: string | null;
  aircraft: string | null;
  details: ScheduleItemDetails;
  updated_at: string;
}

export interface DateCount {
  date: string;
  count: number;
}

export interface SourceHealth {
  source_id: string;
  feed: string;
  direction: Direction | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  stale: boolean;
  error: string | null;
}

export interface SourceInfo {
  id: string;
  name: string;
  url: string | null;
  health: SourceHealth[];
}

export interface LocationInfo {
  id: string;
  name: string;
  code: string;
  sources: SourceInfo[];
}

export interface KindInfo {
  kind: string;
  label: string;
  locations: LocationInfo[];
}

export interface CityInfo {
  id: string;
  name: string;
  timezone: string;
  kinds: KindInfo[];
}

export interface CitiesResponse {
  cities: CityInfo[];
}

export interface CityOption {
  id: string;
  name: string;
  airportCodes: string[];
}

export interface LocationOption {
  id: string;
  name: string;
  code: string;
}

export interface SourceLink {
  id: string;
  name: string;
  url: string | null;
}

export interface ScheduleMeta {
  generated_at: string;
  city_id: string;
  location: string | null;
  kind: string;
  direction: Direction | null;
  date: string | null;
  total: number;
  limit: number;
  offset: number;
  available_dates: DateCount[];
  terminals: string[];
  updated_at: string | null;
  stale: boolean;
  sources: SourceHealth[];
}

export interface ScheduleResponse {
  meta: ScheduleMeta;
  items: ScheduleItem[];
}

export type StatusFilter = "" | "delayed" | "cancelled" | "completed";

export type PeriodFilter = "" | "0-6" | "6-12" | "12-18" | "18-24";

export interface Filters {
  q: string;
  terminal: string;
  period: PeriodFilter;
  status: StatusFilter;
}

export interface DateChip {
  key: string;
  title: string;
  short: string;
  count: number;
  active: boolean;
}

export interface StatsSummary {
  total: number;
  delayed: number;
  cancelled: number;
  completed: number;
}

export type SseState = "connected" | "connecting" | "reconnecting" | "fallback";

export type BoardState = "loading" | "error" | "empty-date" | "empty-filters" | "ready";

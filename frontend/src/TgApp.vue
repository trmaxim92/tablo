<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  fetchCatalog,
  fetchGeoCity,
  fetchSchedule,
  fetchSurgeCity,
  fetchSurgeOverview,
  type GeoCity,
  type SurgeCitySummary,
  type SurgeOverview,
} from "./api";
import SurgeMap from "./components/SurgeMap.vue";
import type { AttendanceEstimate, CitiesResponse, CityInfo, ScheduleItem } from "./types";
import {
  attendanceScopeLabel,
  dateFull,
  dateKeyInTz,
  dateShort,
  formatAge,
  formatTime,
  plural,
  shiftDateKey,
  todayKey,
} from "./utils/format";

interface TelegramUser {
  id?: number;
  first_name?: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
}

interface TelegramWebApp {
  ready?: () => void;
  expand?: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  disableVerticalSwipes?: () => void;
  openLink?: (url: string) => void;
  initDataUnsafe?: { user?: TelegramUser };
}

interface FlightWindow {
  id: string;
  cityId: string;
  cityName: string;
  locationId: string;
  locationName: string;
  date: string;
  slotStart: number;
  label: string;
  flights: ScheduleItem[];
  estimate: number;
  hasEstimate: boolean;
  incomplete: boolean;
  peak: boolean;
}

interface EventCard {
  id: string;
  item: ScheduleItem;
  dateKey: string;
  dateLabel: string;
  windowLabel: string;
  windowMs: number;
  allDay: boolean;
  exitWindow: boolean;
  isPeak: boolean;
  expected: number;
  min: number;
  max: number;
  hasEstimate: boolean;
  title: string;
  metaLine: string;
  address: string;
  scope: string;
}

interface FavoriteItem {
  id: string;
  type: "window" | "event";
  cityName: string;
  title: string;
  subtitle: string;
  estimate: string;
  meta: string;
}

interface SavedPoint {
  id: string;
  name: string;
  lat: number;
  lon: number;
}

interface DemandRecommendation {
  key: string;
  title: string;
  subtitle: string;
  valueText: string;
  score: number;
}

type Tab = "all" | "airports" | "events";
type BottomTab = "radar" | "demand" | "favorites" | "profile";
type EventRange = "48h" | "today" | "tomorrow" | "7d";

const FAVORITES_KEY = "avio_tg_favorites_v1";
const CITY_KEY = "avio_tg_city";
const POINTS_KEY = "avio_tg_points_v1";
const LAST_POINT_KEY = "avio_tg_last_point";

const telegram = (
  window as unknown as { Telegram?: { WebApp?: TelegramWebApp } }
).Telegram?.WebApp;

const catalog = ref<CitiesResponse | null>(null);
const cityId = ref("");
const bottomTab = ref<BottomTab>("radar");
const activeTab = ref<Tab>("all");
const eventRange = ref<EventRange>("48h");
const airportFilter = ref("all");
const loading = ref(true);
const refreshing = ref(false);
const error = ref("");
const windows = ref<FlightWindow[]>([]);
const events = ref<ScheduleItem[]>([]);
const flightsDate = ref("");
const lastUpdatedAt = ref<Date | null>(null);
const cityPickerOpen = ref(false);
const user = ref<TelegramUser | null>(telegram?.initDataUnsafe?.user ?? null);
const nowTick = ref(Date.now());
const favorites = ref<FavoriteItem[]>(loadFavorites());
const toast = ref("");
const citySurge = ref<SurgeCitySummary | null>(null);
const surgeOverview = ref<SurgeOverview | null>(null);
const surgeLoading = ref(false);
const surgeRefreshing = ref(false);
const surgeError = ref("");
const surgeRadius = ref(5);
const surgeUpdatedAt = ref<Date | null>(null);
const userPoint = ref<{ lat: number; lon: number } | null>(loadLastPoint());
const savedPoints = ref<SavedPoint[]>(loadSavedPoints());
const unsupportedGeo = ref<{
  city_id: string;
  name: string;
  lat: number;
  lon: number;
  distance_km: number;
} | null>(null);

let loadSeq = 0;
let surgeSeq = 0;
let tickTimer: number | undefined;
let refreshTimer: number | undefined;
let toastTimer: number | undefined;

const tabs: ReadonlyArray<{ id: Tab; label: string }> = [
  { id: "all", label: "Все" },
  { id: "airports", label: "Аэропорты" },
  { id: "events", label: "События" },
];

const eventRanges: ReadonlyArray<{ id: EventRange; label: string }> = [
  { id: "48h", label: "48 часов" },
  { id: "today", label: "Сегодня" },
  { id: "tomorrow", label: "Завтра" },
  { id: "7d", label: "7 дней" },
];

const navItems: ReadonlyArray<{ id: BottomTab; label: string }> = [
  { id: "radar", label: "Радар" },
  { id: "demand", label: "Спрос" },
  { id: "favorites", label: "Избранное" },
  { id: "profile", label: "Профиль" },
];

const cities = computed(() => catalog.value?.cities ?? []);
const currentCity = computed<CityInfo | null>(
  () => cities.value.find((city) => city.id === cityId.value) ?? cities.value[0] ?? null,
);
const timezone = computed(() => currentCity.value?.timezone || "Europe/Moscow");
const cityName = computed(() => currentCity.value?.name || "Город");
const headerCityName = computed(() => unsupportedGeo.value?.name || cityName.value);
const demandHeaderCity = computed(
  () => surgeOverview.value?.city_name || headerCityName.value,
);
const hasEventsKind = computed(() =>
  Boolean(currentCity.value?.kinds.some((kind) => kind.kind === "event")),
);
const telegramLabel = computed(() => {
  const name = user.value?.first_name;
  return name ? name.toUpperCase() : "AVIO";
});
const updatedLabel = computed(() => {
  if (!lastUpdatedAt.value) return loading.value ? "загружаем данные…" : "";
  return `обновлено ${formatAge(Math.floor((nowTick.value - lastUpdatedAt.value.getTime()) / 1000))}`;
});

const nearestWindow = computed<FlightWindow | null>(() => {
  const value = nowTick.value;
  if (!windows.value.length) return null;
  if (flightsDate.value !== todayKey(timezone.value)) return windows.value[0];
  const nowMinutes = timeParts(new Date(value).toISOString(), timezone.value).minutes;
  return (
    windows.value.find((entry) => entry.slotStart + 30 > nowMinutes) ??
    windows.value[windows.value.length - 1]
  );
});

const airportSummary = computed(() => {
  const locations =
    currentCity.value?.kinds.find((kind) => kind.kind === "plane")?.locations ?? [];
  const entries = locations.map((location) => ({
    id: location.id,
    name: location.name,
    count: 0,
    total: 0,
    incomplete: false,
    peak: 0,
  }));
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  for (const item of windows.value) {
    const entry = byId.get(item.locationId);
    if (!entry) continue;
    entry.count += 1;
    entry.total += item.estimate;
    entry.incomplete = entry.incomplete || item.incomplete;
    entry.peak = Math.max(entry.peak, item.estimate);
  }
  return entries;
});
const totalWindowEstimate = computed(() =>
  windows.value.reduce((sum, item) => sum + item.estimate, 0),
);
const anyWindowIncomplete = computed(() => windows.value.some((item) => item.incomplete));
const visibleWindows = computed(() =>
  airportFilter.value === "all"
    ? windows.value
    : windows.value.filter((item) => item.locationId === airportFilter.value),
);

const eventCards = computed<EventCard[]>(() => {
  const tz = timezone.value;
  return events.value
    .map((item) => buildEventCard(item, tz))
    .sort((a, b) => a.windowMs - b.windowMs || a.title.localeCompare(b.title, "ru"));
});

const filteredEventCards = computed<EventCard[]>(() => {
  const now = nowTick.value;
  const today = todayKey(timezone.value);
  const tomorrow = shiftDateKey(today, 1);
  const weekEnd = shiftDateKey(today, 6);
  return eventCards.value.filter((card) => {
    if (eventRange.value === "today") return card.dateKey === today;
    if (eventRange.value === "tomorrow") return card.dateKey === tomorrow;
    if (eventRange.value === "7d") return card.dateKey >= today && card.dateKey <= weekEnd;
    if (card.allDay) return card.dateKey === today || card.dateKey === tomorrow;
    return card.windowMs >= now - 15 * 60 * 1000 && card.windowMs <= now + 48 * 3600 * 1000;
  });
});

const nearestEvent = computed<{ card: EventCard; peak: boolean } | null>(() => {
  const now = nowTick.value;
  const upcoming = eventCards.value.filter(
    (card) => !card.allDay && card.windowMs >= now - 15 * 60 * 1000 && card.expected > 0,
  );
  const peaks = upcoming.filter((card) => card.isPeak);
  if (peaks.length) return { card: peaks[0], peak: true };
  if (upcoming.length) return { card: upcoming[0], peak: false };
  const first = eventCards.value[0];
  return first ? { card: first, peak: first.isPeak } : null;
});

const surgeUpdatedLabel = computed(() => {
  if (!surgeUpdatedAt.value) return surgeLoading.value ? "загружаем спрос…" : "";
  return `обновлено ${formatAge(
    Math.floor((nowTick.value - surgeUpdatedAt.value.getTime()) / 1000),
  )}`;
});

const demandRecommendations = computed<DemandRecommendation[]>(() => {
  const overview = surgeOverview.value;
  if (!overview?.available) return [];
  const items: DemandRecommendation[] = [];
  for (const airport of overview.airports ?? []) {
    const window = nextWindowForLocation(airport.location_id);
    const flow = window?.estimate ?? 0;
    const score =
      ((airport.here ?? 0) + 0.2) *
        (1 + Math.min(flow, 2500) / 1500) /
        (1 + (airport.distance_km ?? 0) / 20);
    const parts = [formatSurgeNumber(airport.here ?? 0)];
    if (window) {
      parts.push(`${window.label} · ≈${formatNumber(flow)} чел.`);
    }
    parts.push(`${airport.distance_km.toFixed(1)} км · ${airport.bearing}`);
    items.push({
      key: `airport:${airport.location_id}`,
      title: airport.name,
      subtitle: parts.join(" · "),
      valueText: formatSurgeNumber(airport.here ?? 0),
      score,
    });
  }
  for (const peak of overview.peaks ?? []) {
    const score = peak.value / (1 + peak.distance_km / 10);
    items.push({
      key: `peak:${peak.lat}:${peak.lon}`,
      title: peak.address || `${peak.bearing} от вас`,
      subtitle: `${peak.distance_km.toFixed(1)} км · ${peak.bearing}`,
      valueText: formatSurgeNumber(peak.value),
      score,
    });
  }
  return items.sort((a, b) => b.score - a.score).slice(0, 3);
});

const favoriteIds = computed(() => new Set(favorites.value.map((entry) => entry.id)));

watch(
  favorites,
  (value) => {
    try {
      localStorage.setItem(FAVORITES_KEY, JSON.stringify(value));
    } catch {
      // localStorage может быть недоступен в приватном режиме.
    }
  },
  { deep: true },
);

function loadFavorites(): FavoriteItem[] {
  try {
    const raw = localStorage.getItem(FAVORITES_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as FavoriteItem[]) : [];
  } catch {
    return [];
  }
}

function loadSavedPoints(): SavedPoint[] {
  try {
    const raw = localStorage.getItem(POINTS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as SavedPoint[]) : [];
  } catch {
    return [];
  }
}

function loadLastPoint(): { lat: number; lon: number } | null {
  try {
    const raw = localStorage.getItem(LAST_POINT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as unknown;
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as { lat?: unknown }).lat === "number" &&
      typeof (parsed as { lon?: unknown }).lon === "number"
    ) {
      return {
        lat: (parsed as { lat: number }).lat,
        lon: (parsed as { lon: number }).lon,
      };
    }
  } catch {
    // ignore
  }
  return null;
}

watch(
  savedPoints,
  (value) => {
    try {
      localStorage.setItem(POINTS_KEY, JSON.stringify(value));
    } catch {
      // ignore
    }
  },
  { deep: true },
);

function formatSurgeValue(value: number, rubles: boolean): string {
  return rubles ? `+${Math.round(value)} ₽` : `×${value.toFixed(2)}`;
}

function formatSurgeNumber(value: number): string {
  return formatSurgeValue(value, surgeOverview.value?.rubles ?? false);
}

function nextWindowForLocation(locationId: string): FlightWindow | null {
  const list = windows.value.filter((item) => item.locationId === locationId);
  if (!list.length) return null;
  if (flightsDate.value !== todayKey(timezone.value)) return list[0];
  const nowMinutes = timeParts(new Date(nowTick.value).toISOString(), timezone.value).minutes;
  return (
    list.find((item) => item.slotStart + 30 > nowMinutes) ?? list[list.length - 1]
  );
}

async function loadSurge(silent = false): Promise<void> {
  if (!currentCity.value) return;
  const seq = ++surgeSeq;
  if (!silent) {
    surgeLoading.value = true;
    surgeError.value = "";
  }
  surgeRefreshing.value = true;
  try {
    const overview = await fetchSurgeOverview(
      userPoint.value ? "" : currentCity.value.id,
      {
        lat: userPoint.value?.lat ?? null,
        lon: userPoint.value?.lon ?? null,
        radius: surgeRadius.value,
      },
    );
    if (seq !== surgeSeq) return;
    surgeOverview.value = overview;
    if (overview.available) {
      surgeUpdatedAt.value = new Date();
      surgeError.value = "";
    } else {
      surgeError.value = overview.reason || "Сервис спроса временно недоступен";
    }
  } catch (caught) {
    if (seq !== surgeSeq) return;
    surgeError.value =
      caught instanceof Error ? caught.message : "Не удалось загрузить спрос";
  } finally {
    if (seq === surgeSeq) {
      surgeLoading.value = false;
      surgeRefreshing.value = false;
    }
  }
}

function clearPoint(): void {
  userPoint.value = null;
  try {
    localStorage.removeItem(LAST_POINT_KEY);
  } catch {
    // ignore
  }
}

function setUserPoint(lat: number | null, lon: number | null): void {
  if (lat === null || lon === null) {
    clearPoint();
  } else {
    userPoint.value = { lat, lon };
    try {
      localStorage.setItem(LAST_POINT_KEY, JSON.stringify({ lat, lon }));
    } catch {
      // ignore
    }
  }
  void loadSurge(true);
}

async function handleGeoPosition(lat: number, lon: number): Promise<void> {
  if (!catalog.value) {
    try {
      catalog.value = await fetchCatalog();
    } catch {
      // ignore
    }
  }
  let geo: GeoCity | null = null;
  try {
    geo = await fetchGeoCity(lat, lon);
  } catch {
    geo = null;
  }
  userPoint.value = { lat, lon };
  try {
    localStorage.setItem(LAST_POINT_KEY, JSON.stringify({ lat, lon }));
  } catch {
    // ignore
  }
  if (
    geo &&
    geo.schedule_supported &&
    cities.value.some((city) => city.id === geo.city_id)
  ) {
    unsupportedGeo.value = null;
    if (geo.city_id !== cityId.value) {
      cityId.value = geo.city_id;
      try {
        localStorage.setItem(CITY_KEY, geo.city_id);
      } catch {
        // ignore
      }
      resetCityView();
      await loadData();
    }
  } else if (geo) {
    unsupportedGeo.value = {
      city_id: geo.city_id,
      name: geo.city_name,
      lat,
      lon,
      distance_km: geo.distance_km,
    };
    windows.value = [];
    events.value = [];
    lastUpdatedAt.value = null;
    citySurge.value = null;
  }
  if (bottomTab.value === "demand") void loadSurge(true);
}

function locateMe(): void {
  if (!navigator.geolocation) {
    showToast("Геолокация недоступна");
    return;
  }
  showToast("Определяем местоположение…");
  navigator.geolocation.getCurrentPosition(
    (position) => {
      void handleGeoPosition(position.coords.latitude, position.coords.longitude);
    },
    () => showToast("Не удалось получить геолокацию"),
    { enableHighAccuracy: true, timeout: 15000 },
  );
}

function autoDetectCity(): void {
  if (new URLSearchParams(window.location.search).get("city")) return;
  if (!navigator.geolocation) return;
  navigator.geolocation.getCurrentPosition(
    (position) => {
      void handleGeoPosition(position.coords.latitude, position.coords.longitude);
    },
    () => {
      // Пользователь не дал доступ к геолокации — оставляем выбранный город.
    },
    { enableHighAccuracy: false, timeout: 8000, maximumAge: 300000 },
  );
}

function pickPoint(lat: number, lon: number): void {
  setUserPoint(lat, lon);
}

function selectSavedPoint(point: SavedPoint): void {
  setUserPoint(point.lat, point.lon);
}

function saveCurrentPoint(): void {
  if (!userPoint.value) {
    showToast("Сначала укажите точку");
    return;
  }
  const id = `p:${userPoint.value.lat.toFixed(3)}:${userPoint.value.lon.toFixed(3)}`;
  if (savedPoints.value.some((point) => point.id === id)) {
    showToast("Точка уже сохранена");
    return;
  }
  savedPoints.value.push({
    id,
    name: `Точка ${savedPoints.value.length + 1}`,
    lat: userPoint.value.lat,
    lon: userPoint.value.lon,
  });
  showToast("Точка сохранена");
}

function removeSavedPoint(id: string): void {
  savedPoints.value = savedPoints.value.filter((point) => point.id !== id);
}

async function chooseCityForDemand(id: string): Promise<void> {
  if (id === cityId.value) return;
  cityId.value = id;
  try {
    localStorage.setItem(CITY_KEY, id);
  } catch {
    // ignore
  }
  unsupportedGeo.value = null;
  clearPoint();
  resetCityView();
  await loadData();
  await loadSurge(true);
}

function timeParts(iso: string, tz: string): { minutes: number } {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return { minutes: 0 };
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  let hours = 0;
  let minutes = 0;
  for (const part of parts) {
    if (part.type === "hour") hours = Number(part.value);
    if (part.type === "minute") minutes = Number(part.value);
  }
  return { minutes: hours * 60 + minutes };
}

function tzOffsetMs(utcMs: number, tz: string): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(utcMs));
  const map: Record<string, number> = {};
  for (const part of parts) {
    if (part.type !== "literal") map[part.type] = Number(part.value);
  }
  const wallMs = Date.UTC(
    map.year ?? 1970,
    (map.month ?? 1) - 1,
    map.day ?? 1,
    map.hour ?? 0,
    map.minute ?? 0,
    map.second ?? 0,
  );
  return wallMs - utcMs;
}

function localToUtcMs(dateKey: string, minutes: number, tz: string): number {
  const [year, month, day] = dateKey.split("-").map(Number);
  const hours = Math.floor(minutes / 60);
  const mins = minutes % 60;
  const guess = Date.UTC(year, month - 1, day, hours, mins);
  return guess - tzOffsetMs(guess, tz);
}

function formatMinutes(total: number): string {
  if (total >= 1440) return "24:00";
  const hours = Math.floor(total / 60);
  const minutes = total % 60;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}`;
}

function formatNumber(value: number): string {
  return value.toLocaleString("ru-RU");
}

function passengerEstimate(item: ScheduleItem): AttendanceEstimate | null {
  const value = item.details?.passenger_estimate;
  if (!value || typeof value !== "object") return null;
  return value as AttendanceEstimate;
}

function eventEstimate(item: ScheduleItem): AttendanceEstimate | null {
  const value = item.details?.attendance_estimate;
  if (!value || typeof value !== "object") return null;
  return value as AttendanceEstimate;
}

function buildWindows(
  city: CityInfo,
  date: string,
  byLocation: Map<string, ScheduleItem[]>,
): FlightWindow[] {
  const tz = city.timezone;
  const result: FlightWindow[] = [];
  const locations = city.kinds.find((kind) => kind.kind === "plane")?.locations ?? [];
  for (const location of locations) {
    const flights = (byLocation.get(location.id) ?? []).filter(
      (item) => item.status !== "cancelled",
    );
    const buckets = new Map<number, ScheduleItem[]>();
    for (const item of flights) {
      const minutes = timeParts(item.planned_at, tz).minutes;
      const slot = Math.floor(minutes / 30) * 30;
      const bucket = buckets.get(slot) ?? [];
      bucket.push(item);
      buckets.set(slot, bucket);
    }
    for (const [slot, bucket] of buckets) {
      bucket.sort((a, b) => a.planned_at.localeCompare(b.planned_at));
      let estimate = 0;
      let covered = 0;
      for (const flight of bucket) {
        const value = passengerEstimate(flight);
        if (value && typeof value.expected === "number") {
          estimate += value.expected;
          covered += 1;
        }
      }
      const incomplete = covered < bucket.length;
      const peak = !incomplete && (bucket.length >= 6 || estimate >= 900);
      result.push({
        id: `window:${city.id}:${location.id}:${date}:${slot}`,
        cityId: city.id,
        cityName: city.name,
        locationId: location.id,
        locationName: location.name,
        date,
        slotStart: slot,
        label: `${formatMinutes(slot)}–${formatMinutes(slot + 30)}`,
        flights: bucket,
        estimate,
        hasEstimate: covered > 0,
        incomplete,
        peak,
      });
    }
  }
  result.sort(
    (a, b) => a.slotStart - b.slotStart || a.locationName.localeCompare(b.locationName, "ru"),
  );
  return result;
}

function buildEventCard(item: ScheduleItem, tz: string): EventCard {
  const details = item.details || {};
  const estimate = eventEstimate(item);
  const expected = estimate?.expected ?? 0;
  const endsAt = typeof details.ends_at === "string" ? details.ends_at : "";
  const endPrecision = typeof details.end_precision === "string" ? details.end_precision : "";
  const startPrecision =
    typeof details.start_precision === "string" ? details.start_precision : "";

  let dateKey = item.planned_date || dateKeyInTz(item.planned_at, tz);
  let windowStart = 0;
  let windowLabel = "";
  let allDay = false;
  let exitWindow = false;

  if (endsAt && (endPrecision === "estimated" || endPrecision === "datetime")) {
    const endKey = dateKeyInTz(endsAt, tz);
    const endMinutes = timeParts(endsAt, tz).minutes;
    let start = Math.ceil((endMinutes + 30) / 30) * 30;
    dateKey = endKey;
    if (start >= 1440) {
      start -= 1440;
      dateKey = shiftDateKey(endKey, 1);
    }
    windowStart = start;
    windowLabel = `${formatMinutes(start)}–${formatMinutes(start + 30)}`;
    exitWindow = true;
  } else if (startPrecision === "date") {
    allDay = true;
    windowStart = 0;
    windowLabel = "Весь день";
  } else {
    const minutes = timeParts(item.planned_at, tz).minutes;
    windowStart = Math.floor(minutes / 30) * 30;
    windowLabel = `${formatMinutes(windowStart)}–${formatMinutes(windowStart + 30)}`;
  }

  const endTime = endsAt ? formatTime(endsAt, tz) : "";
  const genres = Array.isArray(details.genres)
    ? details.genres.filter(
        (genre): genre is string => typeof genre === "string" && genre.trim().length > 0,
      )
    : [];
  const formatLabel = typeof details.event_format === "string" ? details.event_format : "";
  const venue =
    typeof details.venue === "string" && details.venue ? details.venue : item.place || "";
  const metaParts = [genres[0] || formatLabel, venue].filter(Boolean) as string[];
  if (endTime) metaParts.push(`окончание ${endTime}`);
  const address = typeof details.venue_address === "string" ? details.venue_address : "";

  return {
    id: item.uid,
    item,
    dateKey,
    dateLabel: dateFull(dateKey),
    windowLabel,
    windowMs: localToUtcMs(dateKey, windowStart, tz),
    allDay,
    exitWindow,
    isPeak: expected >= 1000,
    expected,
    min: estimate?.min ?? 0,
    max: estimate?.max ?? 0,
    hasEstimate: Boolean(estimate),
    title: item.title,
    metaLine: metaParts.join(" · "),
    address,
    scope: estimate?.scope ?? "",
  };
}

function nearestAvailableDate(
  lists: ReadonlyArray<ReadonlyArray<{ date: string }>>,
  today: string,
): string | null {
  const dates = lists
    .flatMap((list) => list.map((entry) => entry.date))
    .filter((date) => Boolean(date))
    .sort();
  return dates.find((date) => date >= today) ?? dates[dates.length - 1] ?? null;
}

function pickInitialCity(data: CitiesResponse): string {
  const fromUrl = new URLSearchParams(window.location.search).get("city");
  const stored = localStorage.getItem(CITY_KEY);
  const candidate = (fromUrl || stored || "moscow").toLowerCase();
  if (data.cities.some((city) => city.id === candidate)) return candidate;
  return data.cities[0]?.id ?? "moscow";
}

async function loadData(silent = false): Promise<void> {
  const city = currentCity.value;
  if (!city) return;
  const seq = ++loadSeq;
  if (!silent) {
    loading.value = true;
    error.value = "";
  }
  refreshing.value = true;
  try {
    const tz = city.timezone;
    const today = todayKey(tz);
    const locations = city.kinds.find((kind) => kind.kind === "plane")?.locations ?? [];
    const eventKind = city.kinds.find((kind) => kind.kind === "event");

    const [flightResponses, eventTodayResponse, surgeSummary] = await Promise.all([
      Promise.all(
        locations.map((location) =>
          fetchSchedule({
            city: city.id,
            location: location.id,
            kind: "plane",
            direction: "arrival",
            date: today,
            limit: 500,
          }),
        ),
      ),
      eventKind
        ? fetchSchedule({ city: city.id, kind: "event", date: today, limit: 500 })
        : Promise.resolve(null),
      fetchSurgeCity(city.id).catch(() => null),
    ]);
    if (seq !== loadSeq) return;
    citySurge.value = surgeSummary && surgeSummary.available ? surgeSummary : null;

    let flightDate = today;
    let byLocation = new Map<string, ScheduleItem[]>();
    locations.forEach((location, index) => {
      byLocation.set(location.id, flightResponses[index]?.items ?? []);
    });
    const totalFlights = Array.from(byLocation.values()).reduce(
      (sum, list) => sum + list.length,
      0,
    );
    if (locations.length && totalFlights === 0) {
      const fallback = nearestAvailableDate(
        flightResponses.map((response) => response.meta.available_dates),
        today,
      );
      if (fallback && fallback !== today) {
        flightDate = fallback;
        const responses = await Promise.all(
          locations.map((location) =>
            fetchSchedule({
              city: city.id,
              location: location.id,
              kind: "plane",
              direction: "arrival",
              date: fallback,
              limit: 500,
            }),
          ),
        );
        if (seq !== loadSeq) return;
        byLocation = new Map(
          locations.map((location, index) => [location.id, responses[index]?.items ?? []]),
        );
      }
    }

    const eventResponses: Array<Awaited<ReturnType<typeof fetchSchedule>> | null> = [
      eventTodayResponse,
    ];
    if (eventKind && eventTodayResponse) {
      const rangeEnd = shiftDateKey(today, 7);
      const extraDates = eventTodayResponse.meta.available_dates
        .map((entry) => entry.date)
        .filter((date) => date > today && date <= rangeEnd);
      if (extraDates.length) {
        const extraResponses = await Promise.all(
          extraDates.map((date) =>
            fetchSchedule({ city: city.id, kind: "event", date, limit: 500 }).catch(() => null),
          ),
        );
        if (seq !== loadSeq) return;
        eventResponses.push(...extraResponses);
      }
      const hasAny = eventResponses.some((response) => (response?.items.length ?? 0) > 0);
      if (!hasAny) {
        const fallback = nearestAvailableDate([eventTodayResponse.meta.available_dates], today);
        if (fallback && fallback !== today) {
          const retry = await fetchSchedule({
            city: city.id,
            kind: "event",
            date: fallback,
            limit: 500,
          });
          if (seq !== loadSeq) return;
          eventResponses.push(retry);
        }
      }
    }
    const mergedEvents = new Map<string, ScheduleItem>();
    for (const response of eventResponses) {
      if (!response) continue;
      for (const item of response.items) mergedEvents.set(item.uid, item);
    }

    flightsDate.value = flightDate;
    windows.value = buildWindows(city, flightDate, byLocation);
    events.value = Array.from(mergedEvents.values());
    lastUpdatedAt.value = new Date();
    error.value = "";
  } catch (caught) {
    if (seq !== loadSeq) return;
    if (!silent) {
      error.value = caught instanceof Error ? caught.message : "Не удалось загрузить данные";
    }
  } finally {
    if (seq === loadSeq) {
      loading.value = false;
      refreshing.value = false;
    }
  }
}

async function bootstrap(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    const data = catalog.value ?? (await fetchCatalog());
    catalog.value = data;
    if (!data.cities.some((city) => city.id === cityId.value)) {
      cityId.value = pickInitialCity(data);
    }
    await loadData();
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "Не удалось загрузить каталог";
    loading.value = false;
  }
}

function resetCityView(): void {
  airportFilter.value = "all";
  eventRange.value = "48h";
  activeTab.value = "all";
  windows.value = [];
  events.value = [];
  lastUpdatedAt.value = null;
  citySurge.value = null;
  surgeOverview.value = null;
  surgeUpdatedAt.value = null;
  surgeError.value = "";
}

function chooseCity(id: string): void {
  cityPickerOpen.value = false;
  if (id === cityId.value) return;
  cityId.value = id;
  try {
    localStorage.setItem(CITY_KEY, id);
  } catch {
    // ignore
  }
  bottomTab.value = "radar";
  unsupportedGeo.value = null;
  clearPoint();
  resetCityView();
  void loadData();
}

function chooseCityFromProfile(id: string): void {
  if (id === cityId.value) return;
  cityId.value = id;
  try {
    localStorage.setItem(CITY_KEY, id);
  } catch {
    // ignore
  }
  unsupportedGeo.value = null;
  clearPoint();
  resetCityView();
  void loadData();
}

function cityCode(city: CityInfo): string {
  const codes = city.kinds
    .find((kind) => kind.kind === "plane")
    ?.locations.map((location) => location.code)
    .filter(Boolean);
  return codes && codes.length ? codes.join(" · ") : "—";
}

function toggleFavorite(item: FavoriteItem): void {
  const index = favorites.value.findIndex((entry) => entry.id === item.id);
  if (index >= 0) favorites.value.splice(index, 1);
  else favorites.value.unshift(item);
}

function isFavorite(id: string): boolean {
  return favoriteIds.value.has(id);
}

function windowFavorite(item: FlightWindow): FavoriteItem {
  const count = item.flights.length;
  return {
    id: item.id,
    type: "window",
    cityName: item.cityName,
    title: item.locationName,
    subtitle: item.label,
    estimate: estimateText(item),
    meta: `${count} ${plural(count, "рейс", "рейса", "рейсов")} · ${
      item.incomplete ? "неполная оценка" : "по вместимости"
    }`,
  };
}

function eventFavorite(card: EventCard): FavoriteItem {
  return {
    id: `event:${cityId.value}:${card.item.uid}`,
    type: "event",
    cityName: cityName.value,
    title: card.title,
    subtitle: `${card.dateLabel}, ${card.windowLabel}`,
    estimate: card.hasEstimate ? `≈ ${formatNumber(card.expected)}` : "—",
    meta: card.hasEstimate
      ? `оценка · ${attendanceScopeLabel(card.scope)}`
      : "нет оценки",
  };
}

function estimateText(item: FlightWindow): string {
  return item.hasEstimate ? `≈ ${formatNumber(item.estimate)}` : "≈ —";
}

function windowToneClass(item: FlightWindow): string {
  if (item.incomplete) return "text-[#6c4bc9]";
  if (item.peak) return "text-[#d92d20]";
  return "text-[#1d9a63]";
}

function windowPillClass(item: FlightWindow): string {
  if (item.incomplete) return "bg-[#f1ecff] text-[#6c4bc9] border-[#ddd2fb]";
  if (item.peak) return "bg-[#fdecec] text-[#c22b22] border-[#f5c6c2]";
  return "bg-[#e9f7ef] text-[#1d7a51] border-[#c9ecd8]";
}

function windowStatusText(item: FlightWindow): string {
  if (item.incomplete) return "неполная оценка";
  return item.peak ? "пик" : "спокойно";
}

function windowNote(item: FlightWindow): string {
  return item.incomplete ? "данные требуют проверки" : updatedLabel.value;
}

function airportSub(entry: {
  count: number;
  total: number;
  incomplete: boolean;
  peak: number;
}): string {
  if (entry.count === 0) return "нет окон";
  if (entry.incomplete) return `≈ ${formatNumber(entry.total)} · уточняется`;
  return `пик ≈${formatNumber(entry.peak)}`;
}

function eventTopLabel(card: EventCard): string {
  if (card.exitWindow) return card.isPeak ? "Пик выхода" : "Окно выхода";
  return card.allDay ? "Событие · весь день" : "Событие";
}

function eventEstimateCaption(card: EventCard): string {
  if (!card.hasEstimate) return "нет данных";
  if (card.exitWindow) return "зрителей выйдет";
  return attendanceScopeLabel(card.scope);
}

function eventAudienceLine(card: EventCard): string {
  if (!card.hasEstimate) return "Оценка аудитории: нет данных";
  return `Оценка аудитории ≈ ${formatNumber(card.expected)}`;
}

function eventRangeLine(card: EventCard): string {
  if (!card.hasEstimate) return "";
  return `${formatNumber(card.min)}–${formatNumber(card.max)} человек`;
}

function eventStatusLabel(card: EventCard): string {
  return card.isPeak ? "пик" : "спокойно";
}

function eventAccent(card: EventCard): string {
  return card.isPeak ? "text-[#d92d20]" : "text-[#0f1a2e]";
}

function eventPill(card: EventCard): string {
  return card.isPeak
    ? "bg-[#fdecec] text-[#c22b22] border-[#f5c6c2]"
    : "bg-[#e9f7ef] text-[#1d7a51] border-[#c9ecd8]";
}

function eventShareText(card: EventCard): string {
  const lines = [card.title, `${card.dateLabel}, ${card.windowLabel}`];
  if (card.metaLine) lines.push(card.metaLine);
  if (card.address) lines.push(card.address);
  if (card.hasEstimate) {
    lines.push(
      `Оценка аудитории: ≈ ${formatNumber(card.expected)} (${formatNumber(card.min)}–${formatNumber(card.max)} человек)`,
    );
  }
  return lines.join("\n");
}

function copyText(text: string): void {
  const write = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      textarea.remove();
    }
    showToast("Скопировано");
  };
  void write();
}

function copyEvent(card: EventCard): void {
  copyText(eventShareText(card));
}

function openNavigator(card: EventCard): void {
  if (!card.address) return;
  const query = encodeURIComponent(`${cityName.value}, ${card.address}`);
  const url = `https://yandex.ru/maps/?text=${query}`;
  if (telegram?.openLink) telegram.openLink(url);
  else window.open(url, "_blank", "noopener,noreferrer");
}

function showToast(message: string): void {
  toast.value = message;
  if (toastTimer !== undefined) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = "";
  }, 2000);
}

function refresh(): void {
  if (bottomTab.value === "demand") {
    if (surgeRefreshing.value) return;
    void loadSurge(true);
    return;
  }
  if (refreshing.value) return;
  void loadData(true);
}

function formatFavoriteDate(): string {
  return dateFull(todayKey(timezone.value));
}

function surgeTrendColor(): string {
  const direction = surgeOverview.value?.trend?.direction;
  if (direction === "up") return "text-[#d92d20]";
  if (direction === "down") return "text-[#1d9a63]";
  return "text-[#5b6474]";
}

function surgeTrendText(): string {
  const trend = surgeOverview.value?.trend;
  if (!trend?.available) return "";
  const pct = Math.round((trend.change_pct ?? 0) * 100);
  const sign = pct > 0 ? "+" : "";
  const label =
    trend.direction === "up"
      ? "рост"
      : trend.direction === "down"
        ? "снижение"
        : "стабильно";
  return `${label} ${sign}${pct}% за 30 мин`;
}

onMounted(() => {
  try {
    telegram?.ready?.();
    telegram?.expand?.();
    const supports = (version: string): boolean =>
      Boolean(telegram?.isVersionAtLeast?.(version));
    if (supports("6.1")) {
      telegram?.setHeaderColor?.("#f4f6fa");
      telegram?.setBackgroundColor?.("#f4f6fa");
    }
    if (supports("6.7")) {
      telegram?.disableVerticalSwipes?.();
    }
  } catch {
    // Вне Telegram SDK может отсутствовать.
  }
  if (telegram?.initDataUnsafe?.user) user.value = telegram.initDataUnsafe.user;
  document.title = "Avio · Радар";
  tickTimer = window.setInterval(() => {
    nowTick.value = Date.now();
  }, 15000);
  refreshTimer = window.setInterval(() => {
    if (document.visibilityState !== "visible") return;
    if (bottomTab.value === "radar" && !refreshing.value) {
      void loadData(true);
    } else if (bottomTab.value === "demand" && !surgeRefreshing.value) {
      void loadSurge(true);
    }
  }, 60000);
  void bootstrap();
  autoDetectCity();
});

watch(bottomTab, (tab) => {
  if (tab === "demand" && !surgeLoading.value) {
    void loadSurge();
  }
});

onBeforeUnmount(() => {
  if (tickTimer !== undefined) window.clearInterval(tickTimer);
  if (refreshTimer !== undefined) window.clearInterval(refreshTimer);
  if (toastTimer !== undefined) window.clearTimeout(toastTimer);
});
</script>

<template>
  <div class="relative min-h-[100dvh] bg-[#f4f6fa] text-[#0f1a2e] antialiased">
    <div class="relative mx-auto flex min-h-[100dvh] w-full max-w-[430px] flex-col pb-28">
      <!-- Радар -->
      <template v-if="bottomTab === 'radar'">
        <header
          class="flex items-start justify-between gap-2 px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]"
        >
          <div class="min-w-0">
            <h1 class="text-[28px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
              Радар
            </h1>
            <div class="mt-2 flex items-center gap-1.5 text-[11px] text-[#7b8595]">
              <span
                class="h-1.5 w-1.5 rounded-full"
                :class="loading ? 'animate-pulse bg-[#c3cad6]' : 'bg-[#2fa36b]'"
              ></span>
              {{ updatedLabel }}
            </div>
            <div
              class="mt-0.5 text-[10px] font-bold uppercase tracking-[0.14em] text-[#c22b22]"
            >
              Telegram · {{ telegramLabel }}
            </div>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <button
              type="button"
              class="inline-flex h-10 max-w-[170px] items-center gap-1.5 rounded-full border border-[#e3e8f0] bg-white px-3 text-sm font-bold text-[#0f1a2e] shadow-[0_6px_16px_-12px_rgba(15,26,46,0.5)] transition active:scale-95"
              @click="cityPickerOpen = true"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.9"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 shrink-0 text-[#d92d20]"
                aria-hidden="true"
              >
                <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" />
                <circle cx="12" cy="10" r="2.3" />
              </svg>
              <span class="truncate">{{ headerCityName }}</span>
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-3.5 w-3.5 shrink-0 text-[#98a2b3]"
                aria-hidden="true"
              >
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <button
              type="button"
              aria-label="Обновить данные"
              :disabled="refreshing"
              class="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#e3e8f0] bg-white text-[#d92d20] shadow-[0_6px_16px_-12px_rgba(15,26,46,0.5)] transition active:scale-95 disabled:opacity-50"
              @click="refresh"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-5 w-5"
                :class="{ 'animate-spin': refreshing }"
                aria-hidden="true"
              >
                <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />
              </svg>
            </button>
          </div>
        </header>

        <section
          v-if="unsupportedGeo"
          class="mx-4 mt-1 rounded-3xl border border-[#e6eaf1] bg-white p-5 text-center shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
        >
          <div class="text-3xl" aria-hidden="true">📍</div>
          <h2 class="mt-2 text-base font-extrabold text-[#0f1a2e]">
            В городе {{ unsupportedGeo.name }} пока нет данных
          </h2>
          <p class="mt-1.5 text-xs leading-relaxed text-[#7b8595]">
            Аэропортов и событий в базе для этого города нет. Раздел «Спрос» уже
            работает по вашей геолокации.
          </p>
          <div class="mt-4 flex flex-col gap-2">
            <button
              type="button"
              class="h-10 rounded-xl bg-[#d92d20] text-xs font-bold text-white transition active:scale-[0.98]"
              @click="bottomTab = 'demand'; void loadSurge()"
            >
              Открыть «Спрос»
            </button>
            <button
              type="button"
              class="h-10 rounded-xl border border-[#e6eaf1] bg-[#f8fafc] text-xs font-bold text-[#5b6474] transition active:scale-[0.98]"
              @click="cityPickerOpen = true"
            >
              Выбрать доступный город
            </button>
          </div>
        </section>

        <template v-if="!unsupportedGeo">
          <!-- Сводка: события -->
          <section
            v-if="activeTab === 'events' && nearestEvent"
          class="mx-4 rounded-3xl border border-[#e6eaf1] bg-white px-4 py-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="text-[10px] font-bold uppercase tracking-[0.14em] text-[#98a2b3]">
                {{ nearestEvent.peak ? "Ближайший пик выхода" : "Ближайшее событие" }}
              </div>
              <div class="mt-0.5 text-[11px] font-medium text-[#98a2b3]">
                {{ dateShort(nearestEvent.card.dateKey) }}
              </div>
              <div class="mt-1 flex items-baseline gap-2">
                <span class="font-mono text-[30px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
                  {{
                    nearestEvent.card.windowLabel === "Весь день"
                      ? "День"
                      : nearestEvent.card.windowLabel.split("–")[0]
                  }}
                </span>
              </div>
              <div class="mt-1 truncate text-sm font-semibold text-[#5b6474]">
                {{ nearestEvent.card.title }}
              </div>
            </div>
            <div class="shrink-0 text-right">
              <div
                class="font-mono text-[28px] font-extrabold leading-none"
                :class="nearestEvent.peak ? 'text-[#d92d20]' : 'text-[#0f1a2e]'"
              >
                {{
                  nearestEvent.card.hasEstimate
                    ? `≈${formatNumber(nearestEvent.card.expected)}`
                    : "≈ —"
                }}
              </div>
              <div class="mt-1 text-[10px] text-[#98a2b3]">
                {{
                  nearestEvent.card.exitWindow
                    ? "зрителей"
                    : attendanceScopeLabel(nearestEvent.card.scope)
                }}
              </div>
            </div>
          </div>
        </section>

        <!-- Сводка: окна аэропортов -->
        <section
          v-else-if="activeTab !== 'events' && nearestWindow"
          class="mx-4 rounded-3xl border border-[#e6eaf1] bg-white px-4 py-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="text-[10px] font-bold uppercase tracking-[0.14em] text-[#98a2b3]">
                Ближайшее окно
              </div>
              <div class="mt-1 font-mono text-[30px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
                {{ formatMinutes(nearestWindow.slotStart) }}
              </div>
              <div class="mt-1 truncate text-sm font-semibold text-[#5b6474]">
                {{ nearestWindow.locationName }}
              </div>
            </div>
            <div class="shrink-0 text-right">
              <div
                class="font-mono text-[28px] font-extrabold leading-none"
                :class="windowToneClass(nearestWindow)"
              >
                {{ estimateText(nearestWindow) }}
              </div>
              <div class="mt-1 text-[10px] text-[#98a2b3]">
                {{ nearestWindow.incomplete ? "неполная оценка" : "чел." }}
              </div>
            </div>
          </div>
        </section>

        <div class="mx-4 mt-3 grid grid-cols-3 gap-1.5 rounded-2xl border border-[#e6eaf1] bg-white p-1.5 shadow-[0_8px_20px_-18px_rgba(15,26,46,0.45)]">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            class="flex h-9 items-center justify-center gap-1.5 rounded-xl text-xs font-bold transition"
            :class="
              activeTab === tab.id
                ? 'bg-[#fdecec] text-[#c22b22]'
                : 'text-[#7b8595] active:bg-[#f4f6fa]'
            "
            @click="activeTab = tab.id"
          >
            <svg
              v-if="tab.id === 'airports'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <path
                d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"
              />
            </svg>
            <svg
              v-else-if="tab.id === 'events'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <rect x="3" y="5" width="18" height="16" rx="3" />
              <path d="M8 3v4M16 3v4M3 10h18" />
            </svg>
            <svg
              v-else
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <path d="M4 6h16M4 12h16M4 18h10" />
            </svg>
            {{ tab.label }}
          </button>
        </div>

        <div class="mt-3 flex-1 space-y-3 px-4">
          <!-- Фильтры аэропортов -->
          <div
            v-if="!loading && !error && activeTab === 'airports' && airportSummary.length"
            class="no-scrollbar -mx-1 flex gap-2 overflow-x-auto px-1 pb-1"
          >
            <button
              type="button"
              class="shrink-0 rounded-xl border px-3 py-2 text-left transition"
              :class="
                airportFilter === 'all'
                  ? 'border-[#f3b3ae] bg-[#fdecec] text-[#c22b22]'
                  : 'border-[#e6eaf1] bg-white text-[#0f1a2e]'
              "
              @click="airportFilter = 'all'"
            >
              <div class="text-xs font-bold">Все</div>
              <div class="mt-0.5 text-[10px] text-[#7b8595]">
                {{
                  windows.length
                    ? `≈ ${formatNumber(totalWindowEstimate)}${anyWindowIncomplete ? " · уточняется" : ""}`
                    : "нет окон"
                }}
              </div>
            </button>
            <button
              v-for="entry in airportSummary"
              :key="entry.id"
              type="button"
              class="shrink-0 rounded-xl border px-3 py-2 text-left transition"
              :class="
                airportFilter === entry.id
                  ? 'border-[#f3b3ae] bg-[#fdecec] text-[#c22b22]'
                  : 'border-[#e6eaf1] bg-white text-[#0f1a2e]'
              "
              @click="airportFilter = entry.id"
            >
              <div class="text-xs font-bold">{{ entry.name }}</div>
              <div class="mt-0.5 text-[10px] text-[#7b8595]">{{ airportSub(entry) }}</div>
            </button>
          </div>

          <!-- Фильтры периода событий -->
          <div
            v-if="!loading && !error && activeTab === 'events' && hasEventsKind"
            class="grid grid-cols-4 gap-2"
          >
            <button
              v-for="range in eventRanges"
              :key="range.id"
              type="button"
              class="h-10 rounded-xl border text-xs font-bold transition"
              :class="
                eventRange === range.id
                  ? 'border-[#f3b3ae] bg-[#fdecec] text-[#c22b22]'
                  : 'border-[#e6eaf1] bg-white text-[#5b6474]'
              "
              @click="eventRange = range.id"
            >
              {{ range.label }}
            </button>
          </div>

          <div v-if="loading" class="space-y-3" role="status" aria-label="Загрузка">
            <div
              v-for="index in 3"
              :key="index"
              class="h-36 animate-pulse rounded-2xl border border-[#e6eaf1] bg-white"
            ></div>
          </div>

          <div
            v-else-if="error"
            class="rounded-2xl border border-[#f5c6c2] bg-[#fef3f2] p-4 text-center"
          >
            <p class="text-sm text-[#c22b22]">{{ error }}</p>
            <button
              type="button"
              class="mt-3 inline-flex h-9 items-center rounded-xl bg-[#d92d20] px-4 text-xs font-bold text-white"
              @click="bootstrap"
            >
              Повторить
            </button>
          </div>

          <template v-else>
            <template v-if="activeTab === 'all' || activeTab === 'airports'">
              <div
                v-if="!visibleWindows.length"
                class="rounded-2xl border border-[#e6eaf1] bg-white p-6 text-center text-sm text-[#7b8595]"
              >
                На {{ flightsDate ? dateFull(flightsDate) : "сегодня" }} прилётов нет.
              </div>
              <article
                v-for="item in visibleWindows"
                :key="item.id"
                class="rounded-2xl border border-[#e6eaf1] bg-white p-4 shadow-[0_10px_28px_-24px_rgba(15,26,46,0.4)]"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[10px] font-bold uppercase tracking-[0.15em] text-[#98a2b3]">
                      Окно
                    </div>
                    <div class="mt-1 font-mono text-[26px] font-extrabold leading-tight tracking-tight text-[#0f1a2e]">
                      {{ item.label }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div
                      class="font-mono text-[26px] font-extrabold leading-none"
                      :class="windowToneClass(item)"
                    >
                      {{ estimateText(item) }}
                    </div>
                    <div class="mt-1 text-[10px] leading-tight text-[#98a2b3]">
                      {{ item.incomplete ? "неполная оценка" : "по вместимости" }}
                    </div>
                  </div>
                </div>
                <div class="mt-3 flex items-end justify-between gap-3">
                  <div class="min-w-0">
                    <div class="truncate text-[17px] font-bold text-[#0f1a2e]">
                      {{ item.locationName }}
                    </div>
                    <div class="mt-0.5 text-xs text-[#7b8595]">
                      {{ item.flights.length }}
                      {{ plural(item.flights.length, "рейс", "рейса", "рейсов") }} · выход
                      пассажиров
                    </div>
                    <div class="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11px]">
                      <span
                        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide"
                        :class="windowPillClass(item)"
                      >
                        <span class="h-1.5 w-1.5 rounded-full bg-current"></span>
                        {{ windowStatusText(item) }}
                      </span>
                      <span class="text-[#98a2b3]">{{ windowNote(item) }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    :aria-label="isFavorite(item.id) ? 'Убрать из избранного' : 'В избранное'"
                    class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#e6eaf1] bg-[#f8fafc] transition active:scale-90"
                    :class="isFavorite(item.id) ? 'text-[#d92d20]' : 'text-[#98a2b3]'"
                    @click="toggleFavorite(windowFavorite(item))"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      :fill="isFavorite(item.id) ? 'currentColor' : 'none'"
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      class="h-5 w-5"
                      aria-hidden="true"
                    >
                      <path
                        d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"
                      />
                    </svg>
                  </button>
                </div>
              </article>
            </template>

            <template v-if="(activeTab === 'all' || activeTab === 'events') && hasEventsKind">
              <div
                v-if="activeTab === 'all'"
                class="flex items-center justify-between px-1 pt-2"
              >
                <h2 class="text-sm font-extrabold text-[#0f1a2e]">События</h2>
                <span class="text-[11px] text-[#98a2b3]">ближайшие</span>
              </div>
              <div
                v-if="!filteredEventCards.length"
                class="rounded-2xl border border-[#e6eaf1] bg-white p-6 text-center text-sm text-[#7b8595]"
              >
                Событий за выбранный период нет.
              </div>
              <article
                v-for="card in filteredEventCards"
                :key="card.id"
                class="rounded-2xl border border-[#e6eaf1] bg-white p-4 shadow-[0_10px_28px_-24px_rgba(15,26,46,0.4)]"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div
                      class="text-[10px] font-bold uppercase tracking-[0.15em]"
                      :class="card.exitWindow ? 'text-[#d92d20]' : 'text-[#98a2b3]'"
                    >
                      {{ eventTopLabel(card) }}
                    </div>
                    <div class="mt-0.5 text-[11px] font-medium text-[#98a2b3]">
                      {{ card.dateLabel }}
                    </div>
                    <div class="mt-0.5 font-mono text-[26px] font-extrabold leading-tight tracking-tight text-[#0f1a2e]">
                      {{ card.windowLabel }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div
                      class="font-mono text-[26px] font-extrabold leading-none"
                      :class="eventAccent(card)"
                    >
                      {{ card.hasEstimate ? `≈ ${formatNumber(card.expected)}` : "≈ —" }}
                    </div>
                    <div class="mt-1 max-w-[86px] text-[10px] leading-tight text-[#98a2b3]">
                      {{ eventEstimateCaption(card) }}
                    </div>
                  </div>
                </div>

                <div class="mt-3 flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <h3 class="text-[16px] font-bold leading-snug text-[#0f1a2e]">
                      {{ card.title }}
                    </h3>
                    <p v-if="card.metaLine" class="mt-1 text-xs leading-relaxed text-[#7b8595]">
                      {{ card.metaLine }}
                    </p>
                    <div
                      v-if="citySurge?.available && typeof citySurge.here === 'number'"
                      class="mt-1 text-[11px] text-[#7b8595]"
                    >
                      🚕 Кэф такси по городу:
                      <span class="font-bold text-[#c22b22]">
                        {{ formatSurgeValue(citySurge.here, citySurge.rubles ?? false) }}
                      </span>
                    </div>
                    <p
                      v-if="card.address"
                      class="mt-1.5 flex items-start gap-1.5 text-xs leading-relaxed text-[#5b6474]"
                    >
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                        class="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#d92d20]"
                        aria-hidden="true"
                      >
                        <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" />
                        <circle cx="12" cy="10" r="2.5" />
                      </svg>
                      <span>{{ card.address }}</span>
                    </p>
                    <div class="mt-2.5 text-[11px] leading-relaxed text-[#7b8595]">
                      <span class="font-bold text-[#0f1a2e]">{{ eventAudienceLine(card) }}</span>
                      <span v-if="eventRangeLine(card)" class="ml-1.5 text-[#98a2b3]">
                        {{ eventRangeLine(card) }}
                      </span>
                    </div>
                    <div class="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11px]">
                      <span
                        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide"
                        :class="eventPill(card)"
                      >
                        <span class="h-1.5 w-1.5 rounded-full bg-current"></span>
                        {{ eventStatusLabel(card) }}
                      </span>
                      <span class="text-[#98a2b3]">{{ updatedLabel }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    :aria-label="
                      isFavorite(`event:${cityId}:${card.item.uid}`)
                        ? 'Убрать из избранного'
                        : 'В избранное'
                    "
                    class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#e6eaf1] bg-[#f8fafc] transition active:scale-90"
                    :class="
                      isFavorite(`event:${cityId}:${card.item.uid}`)
                        ? 'text-[#d92d20]'
                        : 'text-[#98a2b3]'
                    "
                    @click="toggleFavorite(eventFavorite(card))"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      :fill="
                        isFavorite(`event:${cityId}:${card.item.uid}`)
                          ? 'currentColor'
                          : 'none'
                      "
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      class="h-5 w-5"
                      aria-hidden="true"
                    >
                      <path
                        d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"
                      />
                    </svg>
                  </button>
                </div>

                <div class="mt-3 grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    class="inline-flex h-10 items-center justify-center gap-1.5 rounded-xl border border-[#e6eaf1] bg-white text-xs font-bold text-[#5b6474] transition active:scale-[0.98]"
                    @click="copyEvent(card)"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      class="h-4 w-4"
                      aria-hidden="true"
                    >
                      <rect x="8" y="8" width="12" height="12" rx="2" />
                      <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
                    </svg>
                    Копировать
                  </button>
                  <button
                    type="button"
                    :disabled="!card.address"
                    class="inline-flex h-10 items-center justify-center gap-1.5 rounded-xl border border-[#f3b3ae] bg-[#fef3f2] text-xs font-bold text-[#c22b22] transition active:scale-[0.98] disabled:opacity-40"
                    @click="openNavigator(card)"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      class="h-4 w-4"
                      aria-hidden="true"
                    >
                      <path d="m3 11 19-9-9 19-2-8-8-2z" />
                    </svg>
                    Навигатор
                  </button>
                </div>
              </article>
            </template>
          </template>
        </div>
        </template>
      </template>

      <!-- Спрос и кэф -->
      <template v-else-if="bottomTab === 'demand'">
        <header
          class="flex items-start justify-between gap-2 px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]"
        >
          <div class="min-w-0">
            <h1 class="text-[28px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
              Спрос
            </h1>
            <div class="mt-2 flex items-center gap-1.5 text-[11px] text-[#7b8595]">
              <span
                class="h-1.5 w-1.5 rounded-full"
                :class="surgeLoading ? 'animate-pulse bg-[#c3cad6]' : 'bg-[#2fa36b]'"
              ></span>
              {{ surgeUpdatedLabel }}
            </div>
            <div class="mt-0.5 text-[10px] font-bold uppercase tracking-[0.14em] text-[#c22b22]">
              Telegram · {{ telegramLabel }}
            </div>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <button
              type="button"
              class="inline-flex h-10 max-w-[170px] items-center gap-1.5 rounded-full border border-[#e3e8f0] bg-white px-3 text-sm font-bold text-[#0f1a2e] shadow-[0_6px_16px_-12px_rgba(15,26,46,0.5)] transition active:scale-95"
              @click="cityPickerOpen = true"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.9"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 shrink-0 text-[#d92d20]"
                aria-hidden="true"
              >
                <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" />
                <circle cx="12" cy="10" r="2.3" />
              </svg>
              <span class="truncate">{{ demandHeaderCity }}</span>
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-3.5 w-3.5 shrink-0 text-[#98a2b3]"
                aria-hidden="true"
              >
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <button
              type="button"
              aria-label="Обновить спрос"
              :disabled="surgeRefreshing"
              class="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#e3e8f0] bg-white text-[#d92d20] shadow-[0_6px_16px_-12px_rgba(15,26,46,0.5)] transition active:scale-95 disabled:opacity-50"
              @click="refresh"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-5 w-5"
                :class="{ 'animate-spin': surgeRefreshing }"
                aria-hidden="true"
              >
                <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />
              </svg>
            </button>
          </div>
        </header>

        <div class="space-y-3 px-4">
          <div class="space-y-2">
            <div class="flex flex-wrap gap-2">
              <button
                type="button"
                class="inline-flex h-9 items-center gap-1.5 rounded-xl bg-[#d92d20] px-3 text-xs font-bold text-white shadow-[0_6px_16px_-10px_rgba(217,45,32,0.8)] transition active:scale-95"
                @click="locateMe"
              >
                📍 Моя геолокация
              </button>
              <button
                v-if="userPoint"
                type="button"
                class="inline-flex h-9 items-center rounded-xl border border-[#e6eaf1] bg-white px-3 text-xs font-bold text-[#5b6474] transition active:scale-95"
                @click="setUserPoint(null, null)"
              >
                Центр города
              </button>
              <button
                v-if="userPoint"
                type="button"
                class="inline-flex h-9 items-center rounded-xl border border-[#f3b3ae] bg-[#fef3f2] px-3 text-xs font-bold text-[#c22b22] transition active:scale-95"
                @click="saveCurrentPoint"
              >
                ＋ Сохранить точку
              </button>
            </div>
            <div
              v-if="savedPoints.length"
              class="no-scrollbar -mx-1 flex gap-2 overflow-x-auto px-1 pb-1"
            >
              <div
                v-for="point in savedPoints"
                :key="point.id"
                class="inline-flex shrink-0 items-center rounded-xl border border-[#e6eaf1] bg-white"
              >
                <button
                  type="button"
                  class="h-8 px-3 text-left text-xs font-bold text-[#5b6474]"
                  @click="selectSavedPoint(point)"
                >
                  {{ point.name }}
                </button>
                <button
                  type="button"
                  aria-label="Удалить точку"
                  class="flex h-8 w-8 items-center justify-center text-[#98a2b3]"
                  @click="removeSavedPoint(point.id)"
                >
                  ×
                </button>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-2 text-[11px] text-[#7b8595]">
              <span>Радиус:</span>
              <button
                v-for="radius in [3, 5, 10]"
                :key="radius"
                type="button"
                class="rounded-lg border px-2 py-1 font-bold transition"
                :class="
                  surgeRadius === radius
                    ? 'border-[#f3b3ae] bg-[#fdecec] text-[#c22b22]'
                    : 'border-[#e6eaf1] bg-white text-[#7b8595]'
                "
                @click="surgeRadius = radius; loadSurge(true)"
              >
                {{ radius }} км
              </button>
              <span v-if="userPoint" class="ml-auto font-mono">
                {{ userPoint.lat.toFixed(3) }}, {{ userPoint.lon.toFixed(3) }}
              </span>
              <span v-else class="ml-auto">центр города</span>
            </div>
          </div>

          <div v-if="surgeLoading" class="space-y-3" role="status" aria-label="Загрузка спроса">
            <div class="h-40 animate-pulse rounded-2xl border border-[#e6eaf1] bg-white"></div>
            <div class="h-64 animate-pulse rounded-2xl border border-[#e6eaf1] bg-white"></div>
          </div>

          <div
            v-else-if="surgeError || !surgeOverview?.available"
            class="rounded-2xl border border-[#f5c6c2] bg-[#fef3f2] p-4 text-center"
          >
            <p class="text-sm font-bold text-[#c22b22]">Спрос временно недоступен</p>
            <p class="mt-1 text-xs leading-relaxed text-[#7b7168]">
              {{ surgeError || "Нет данных о кэфах" }}
            </p>
            <button
              type="button"
              class="mt-3 inline-flex h-9 items-center rounded-xl bg-[#d92d20] px-4 text-xs font-bold text-white"
              @click="loadSurge()"
            >
              Повторить
            </button>
          </div>

          <template v-else>
            <section
              class="rounded-3xl border border-[#e6eaf1] bg-white p-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <div class="text-[10px] font-bold uppercase tracking-[0.14em] text-[#98a2b3]">
                    {{ surgeOverview.selected_point?.custom ? "Кэф в выбранной точке" : "Кэф рядом · центр города" }}
                  </div>
                  <div class="mt-1 flex items-baseline gap-2">
                    <span class="font-mono text-[34px] font-extrabold leading-none text-[#d92d20]">
                      {{ formatSurgeValue(surgeOverview.here ?? 0, surgeOverview.rubles ?? false) }}
                    </span>
                    <span class="text-[11px] text-[#7b8595]">
                      сред {{ formatSurgeValue(surgeOverview.avg ?? 0, surgeOverview.rubles ?? false) }} ·
                      макс {{ formatSurgeValue(surgeOverview.max ?? 0, surgeOverview.rubles ?? false) }}
                    </span>
                  </div>
                  <div v-if="surgeOverview.legend" class="mt-1 text-[11px] text-[#7b8595]">
                    {{ surgeOverview.legend }}
                  </div>
                </div>
              </div>

              <div class="mt-3 rounded-xl bg-[#f8fafc] px-3 py-2 text-[11px] leading-relaxed text-[#5b6474]">
                <template v-if="surgeOverview.trend?.available">
                  <span class="font-bold" :class="surgeTrendColor()">{{ surgeTrendText() }}</span>
                  · прогноз через 30 мин:
                  <span class="font-bold text-[#0f1a2e]">
                    {{ formatSurgeValue(surgeOverview.trend.forecast_30m ?? 0, surgeOverview.rubles ?? false) }}
                  </span>
                </template>
                <template v-else>
                  Прогноз кэфа накапливается: собрано наблюдений —
                  {{ surgeOverview.trend?.samples ?? 0 }}
                </template>
              </div>

              <div v-if="(surgeOverview.tariffs ?? []).length" class="mt-3">
                <div class="text-[10px] font-bold uppercase tracking-[0.14em] text-[#98a2b3]">
                  Минимальная поездка
                </div>
                <div class="mt-2 grid grid-cols-2 gap-2">
                  <div
                    v-for="tariff in surgeOverview.tariffs"
                    :key="tariff.name"
                    class="rounded-xl border border-[#e6eaf1] bg-[#f8fafc] px-3 py-2"
                  >
                    <div class="text-[11px] text-[#7b8595]">
                      {{ tariff.name }}
                      <span class="text-[#98a2b3]">от {{ Math.round(tariff.min_cost) }} ₽</span>
                    </div>
                    <div class="font-mono text-lg font-extrabold text-[#0f1a2e]">
                      {{ Math.round(tariff.total) }} ₽
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <section
              class="rounded-3xl border border-[#e6eaf1] bg-white p-3 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="mb-2 px-1">
                <div class="text-sm font-extrabold text-[#0f1a2e]">Карта спроса</div>
                <div class="mt-0.5 text-[11px] text-[#7b8595]">
                  Нажмите на карту, чтобы пересчитать кэф в точке
                </div>
              </div>
              <SurgeMap
                :zones="surgeOverview.zones ?? []"
                :peaks="surgeOverview.peaks ?? []"
                :center-lat="surgeOverview.selected_point?.lat ?? surgeOverview.lat ?? 55.7558"
                :center-lon="surgeOverview.selected_point?.lon ?? surgeOverview.lon ?? 37.6173"
                :rubles="surgeOverview.rubles ?? false"
                :radius-km="surgeOverview.radius_km ?? 5"
                :legend-min="surgeOverview.legend_min ?? null"
                :legend-max="surgeOverview.legend_max ?? null"
                @pick="pickPoint"
              />
            </section>

            <section
              v-if="demandRecommendations.length"
              class="rounded-3xl border border-[#e6eaf1] bg-white p-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="text-sm font-extrabold text-[#0f1a2e]">Куда ехать</div>
              <div class="mt-2 space-y-2">
                <div
                  v-for="(recommendation, index) in demandRecommendations"
                  :key="recommendation.key"
                  class="flex items-center gap-3 rounded-xl border border-[#e6eaf1] bg-[#f8fafc] px-3 py-2"
                >
                  <span
                    class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#fdecec] text-xs font-extrabold text-[#c22b22]"
                  >
                    {{ index + 1 }}
                  </span>
                  <div class="min-w-0 flex-1">
                    <div class="truncate text-xs font-bold text-[#0f1a2e]">
                      {{ recommendation.title }}
                    </div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[#7b8595]">
                      {{ recommendation.subtitle }}
                    </div>
                  </div>
                  <span class="shrink-0 font-mono text-base font-extrabold text-[#d92d20]">
                    {{ recommendation.valueText }}
                  </span>
                </div>
              </div>
            </section>

            <section
              v-if="(surgeOverview.peaks ?? []).length"
              class="rounded-3xl border border-[#e6eaf1] bg-white p-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="flex items-center justify-between">
                <div class="text-sm font-extrabold text-[#0f1a2e]">Где сейчас жарко</div>
                <span class="text-[11px] text-[#98a2b3]">рядом с вами</span>
              </div>
              <div class="mt-2 space-y-2">
                <button
                  v-for="peak in surgeOverview.peaks"
                  :key="`${peak.lat}:${peak.lon}`"
                  type="button"
                  class="flex w-full items-center justify-between gap-3 rounded-xl border border-[#e6eaf1] bg-[#f8fafc] px-3 py-2 text-left transition active:scale-[0.99]"
                  @click="pickPoint(peak.lat, peak.lon)"
                >
                  <div class="min-w-0">
                    <div class="truncate text-xs font-bold text-[#0f1a2e]">
                      {{ peak.address || `${peak.bearing} от вас` }}
                    </div>
                    <div class="mt-0.5 text-[11px] text-[#7b8595]">
                      {{ peak.distance_km.toFixed(1) }} км · {{ peak.bearing }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div class="font-mono text-lg font-extrabold text-[#d92d20]">
                      {{ formatSurgeValue(peak.value, surgeOverview.rubles ?? false) }}
                    </div>
                    <div class="text-[10px] text-[#98a2b3]">
                      до {{ formatSurgeValue(peak.max, surgeOverview.rubles ?? false) }}
                    </div>
                  </div>
                </button>
              </div>
            </section>

            <section
              v-if="(surgeOverview.airports ?? []).length"
              class="rounded-3xl border border-[#e6eaf1] bg-white p-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="text-sm font-extrabold text-[#0f1a2e]">Аэропорты и поток</div>
              <div class="mt-2 space-y-2">
                <button
                  v-for="airport in surgeOverview.airports"
                  :key="airport.location_id"
                  type="button"
                  class="w-full rounded-xl border border-[#e6eaf1] bg-[#f8fafc] px-3 py-2.5 text-left transition active:scale-[0.99]"
                  @click="pickPoint(airport.lat, airport.lon)"
                >
                  <div class="flex items-start justify-between gap-2">
                    <div class="min-w-0">
                      <div class="text-xs font-bold text-[#0f1a2e]">{{ airport.name }}</div>
                      <div class="mt-0.5 text-[11px] text-[#7b8595]">
                        {{ airport.distance_km.toFixed(1) }} км · {{ airport.bearing }}
                      </div>
                    </div>
                    <div class="shrink-0 text-right">
                      <span class="font-mono text-base font-extrabold text-[#d92d20]">
                        {{ formatSurgeValue(airport.here, airport.rubles) }}
                      </span>
                      <div class="text-[10px] text-[#98a2b3]">
                        макс {{ formatSurgeValue(airport.max, airport.rubles) }}
                      </div>
                    </div>
                  </div>
                  <div
                    v-if="nextWindowForLocation(airport.location_id)"
                    class="mt-1.5 flex flex-wrap items-center gap-x-1.5 text-[11px] text-[#5b6474]"
                  >
                    <span class="font-bold text-[#0f1a2e]">
                      {{ nextWindowForLocation(airport.location_id)?.label }}
                    </span>
                    <span>
                      · ≈
                      {{ formatNumber(nextWindowForLocation(airport.location_id)?.estimate ?? 0) }}
                      чел.
                    </span>
                    <span class="text-[#c22b22]">· к окну поток растёт</span>
                  </div>
                  <div v-else class="mt-1.5 text-[11px] text-[#98a2b3]">
                    Окон прилётов на сегодня нет
                  </div>
                </button>
              </div>
            </section>

            <section
              v-if="(surgeOverview.cities ?? []).length"
              class="rounded-3xl border border-[#e6eaf1] bg-white p-4 shadow-[0_12px_30px_-24px_rgba(15,26,46,0.45)]"
            >
              <div class="text-sm font-extrabold text-[#0f1a2e]">Кэф по городам</div>
              <div class="mt-2 grid grid-cols-2 gap-2">
                <button
                  v-for="city in surgeOverview.cities"
                  :key="city.city_id"
                  type="button"
                  class="rounded-xl border px-3 py-2 text-left transition active:scale-[0.98]"
                  :class="
                    city.city_id === cityId
                      ? 'border-[#f3b3ae] bg-[#fdecec]'
                      : 'border-[#e6eaf1] bg-[#f8fafc]'
                  "
                  @click="chooseCityForDemand(city.city_id)"
                >
                  <div
                    class="text-xs font-bold"
                    :class="city.city_id === cityId ? 'text-[#c22b22]' : 'text-[#0f1a2e]'"
                  >
                    {{ city.city_name }}
                  </div>
                  <div class="mt-1 flex items-baseline justify-between gap-1">
                    <span class="font-mono text-lg font-extrabold text-[#d92d20]">
                      {{ formatSurgeValue(city.here, city.rubles) }}
                    </span>
                    <span class="text-[10px] text-[#98a2b3]">
                      ср {{ formatSurgeValue(city.avg, city.rubles) }}
                    </span>
                  </div>
                </button>
              </div>
            </section>
          </template>
        </div>
      </template>

      <!-- Избранное -->
      <template v-else-if="bottomTab === 'favorites'">
        <header class="px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]">
          <h1 class="text-[28px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
            Избранное
          </h1>
          <p class="mt-2 text-xs text-[#7b8595]">
            Окна аэропортов и события, отмеченные звёздочкой
          </p>
        </header>
        <div class="space-y-3 px-4">
          <div
            v-if="!favorites.length"
            class="rounded-2xl border border-[#e6eaf1] bg-white p-6 text-center"
          >
            <div
              class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#fdecec] text-[#d92d20]"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-6 w-6"
                aria-hidden="true"
              >
                <path d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z" />
              </svg>
            </div>
            <p class="mt-3 text-sm font-bold text-[#0f1a2e]">Пока пусто</p>
            <p class="mt-1 text-xs leading-relaxed text-[#7b8595]">
              Нажмите на звёздочку в карточке окна или события — оно появится здесь.
            </p>
          </div>
          <article
            v-for="item in favorites"
            :key="item.id"
            class="rounded-2xl border border-[#e6eaf1] bg-white p-4 shadow-[0_10px_28px_-24px_rgba(15,26,46,0.4)]"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0">
                <div class="text-[10px] font-bold uppercase tracking-[0.15em] text-[#98a2b3]">
                  {{ item.cityName }} · {{ item.type === "window" ? "Окно" : "Событие" }}
                </div>
                <div class="mt-1 text-sm font-bold text-[#0f1a2e]">{{ item.title }}</div>
                <div class="mt-0.5 text-xs text-[#7b8595]">{{ item.subtitle }}</div>
                <div class="mt-1.5 text-[11px] text-[#98a2b3]">{{ item.meta }}</div>
              </div>
              <div class="flex shrink-0 flex-col items-end gap-2">
                <div class="font-mono text-xl font-extrabold text-[#d92d20]">
                  {{ item.estimate }}
                </div>
                <button
                  type="button"
                  aria-label="Убрать из избранного"
                  class="flex h-9 w-9 items-center justify-center rounded-xl border border-[#e6eaf1] bg-[#f8fafc] text-[#d92d20] transition active:scale-90"
                  @click="toggleFavorite(item)"
                >
                  <svg
                    viewBox="0 0 24 24"
                    fill="currentColor"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    class="h-5 w-5"
                    aria-hidden="true"
                  >
                    <path
                      d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"
                    />
                  </svg>
                </button>
              </div>
            </div>
          </article>
        </div>
      </template>

      <!-- Профиль -->
      <template v-else>
        <header class="px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]">
          <h1 class="text-[28px] font-extrabold leading-none tracking-tight text-[#0f1a2e]">
            Профиль
          </h1>
          <p class="mt-2 text-xs text-[#7b8595]">Avio · Telegram Mini App</p>
        </header>
        <div class="space-y-3 px-4">
          <section class="rounded-2xl border border-[#e6eaf1] bg-white p-4">
            <div class="flex items-center gap-3">
              <img
                v-if="user?.photo_url"
                :src="user.photo_url"
                alt=""
                class="h-12 w-12 rounded-2xl object-cover"
              />
              <div
                v-else
                class="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#fdecec] text-base font-bold text-[#d92d20]"
              >
                {{ (user?.first_name || "A").slice(0, 1) }}
              </div>
              <div class="min-w-0">
                <div class="truncate text-base font-bold text-[#0f1a2e]">
                  {{
                    [user?.first_name, user?.last_name].filter(Boolean).join(" ") || "Гость"
                  }}
                </div>
                <div class="truncate text-xs text-[#7b8595]">
                  {{ user?.username ? `@${user.username}` : "Открыто вне Telegram" }}
                </div>
              </div>
            </div>
          </section>

          <section class="rounded-2xl border border-[#e6eaf1] bg-white p-4">
            <div class="text-[10px] font-bold uppercase tracking-[0.15em] text-[#98a2b3]">
              Город
            </div>
            <div class="mt-2.5 flex flex-wrap gap-2">
              <button
                v-for="city in cities"
                :key="city.id"
                type="button"
                class="inline-flex h-9 items-center gap-1.5 rounded-full border px-3.5 text-xs font-bold transition"
                :class="
                  city.id === cityId
                    ? 'border-[#f3b3ae] bg-[#fdecec] text-[#c22b22]'
                    : 'border-[#e6eaf1] bg-[#f8fafc] text-[#5b6474]'
                "
                @click="chooseCityFromProfile(city.id)"
              >
                {{ city.name }}
              </button>
            </div>
            <div class="mt-3 flex items-center justify-between text-xs text-[#7b8595]">
              <span>Часовой пояс</span>
              <span class="font-mono text-[#5b6474]">{{ timezone }}</span>
            </div>
          </section>

          <section class="grid grid-cols-3 gap-2">
            <div class="rounded-2xl border border-[#e6eaf1] bg-white p-3 text-center">
              <div class="font-mono text-xl font-extrabold text-[#0f1a2e]">
                {{ windows.length }}
              </div>
              <div class="mt-0.5 text-[10px] text-[#98a2b3]">окон</div>
            </div>
            <div class="rounded-2xl border border-[#e6eaf1] bg-white p-3 text-center">
              <div class="font-mono text-xl font-extrabold text-[#0f1a2e]">
                {{ events.length }}
              </div>
              <div class="mt-0.5 text-[10px] text-[#98a2b3]">событий</div>
            </div>
            <div class="rounded-2xl border border-[#e6eaf1] bg-white p-3 text-center">
              <div class="font-mono text-xl font-extrabold text-[#d92d20]">
                {{ favorites.length }}
              </div>
              <div class="mt-0.5 text-[10px] text-[#98a2b3]">в избранном</div>
            </div>
          </section>

          <section class="rounded-2xl border border-[#e6eaf1] bg-white p-4">
            <div class="text-[10px] font-bold uppercase tracking-[0.15em] text-[#98a2b3]">
              О приложении
            </div>
            <p class="mt-2 text-xs leading-relaxed text-[#5b6474]">
              Avio Radar — окна прилётов по аэропортам, оценка пассажиропотока и события
              городов. Данные обновляются автоматически каждую минуту.
            </p>
            <p class="mt-2 text-[11px] text-[#98a2b3]">
              {{ formatFavoriteDate() }} · Avio
            </p>
          </section>
        </div>
      </template>
    </div>

    <!-- Выбор города -->
    <div
      v-if="cityPickerOpen"
      class="fixed inset-0 z-50 bg-[#0f1a2e]/40 backdrop-blur-sm"
      @click.self="cityPickerOpen = false"
    >
      <div
        class="absolute inset-x-0 bottom-0 mx-auto max-w-[430px] rounded-t-3xl border-t border-[#e6eaf1] bg-white px-4 pb-[max(18px,env(safe-area-inset-bottom))] pt-3 shadow-2xl"
      >
        <div class="mx-auto h-1 w-10 rounded-full bg-[#dfe4ec]"></div>
        <div class="mt-3 flex items-center justify-between px-1">
          <h2 class="text-base font-extrabold text-[#0f1a2e]">Выберите город</h2>
          <button
            type="button"
            aria-label="Закрыть"
            class="flex h-8 w-8 items-center justify-center rounded-lg text-[#7b8595] active:bg-[#f4f6fa]"
            @click="cityPickerOpen = false"
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-4 w-4"
              aria-hidden="true"
            >
              <path d="M6 6l12 12M18 6 6 18" />
            </svg>
          </button>
        </div>
        <div class="mt-3 grid grid-cols-2 gap-2">
          <button
            v-for="city in cities"
            :key="city.id"
            type="button"
            class="rounded-2xl border px-3.5 py-3 text-left transition active:scale-[0.98]"
            :class="
              city.id === cityId
                ? 'border-[#f3b3ae] bg-[#fdecec]'
                : 'border-[#e6eaf1] bg-[#f8fafc]'
            "
            @click="chooseCity(city.id)"
          >
            <div
              class="text-sm font-bold"
              :class="city.id === cityId ? 'text-[#c22b22]' : 'text-[#0f1a2e]'"
            >
              {{ city.name }}
            </div>
            <div class="mt-0.5 text-[10px] font-semibold uppercase tracking-wide text-[#98a2b3]">
              {{ cityCode(city) }}
            </div>
          </button>
        </div>
      </div>
    </div>

    <!-- Всплывающее уведомление -->
    <div
      v-if="toast"
      role="status"
      class="fixed bottom-24 left-1/2 z-50 -translate-x-1/2 rounded-full bg-[#0f1a2e] px-4 py-2 text-xs font-bold text-white shadow-lg"
    >
      {{ toast }}
    </div>

    <!-- Нижняя навигация -->
    <nav
      class="fixed bottom-0 left-1/2 z-40 w-full max-w-[430px] -translate-x-1/2 border-t border-[#e6eaf1] bg-white/95 backdrop-blur-xl"
    >
      <div class="grid grid-cols-4 px-2 pb-[max(8px,env(safe-area-inset-bottom))] pt-2">
        <button
          v-for="nav in navItems"
          :key="nav.id"
          type="button"
          class="flex flex-col items-center gap-1 rounded-xl py-1 text-[10px] font-bold transition"
          :class="bottomTab === nav.id ? 'text-[#d92d20]' : 'text-[#98a2b3]'"
          @click="bottomTab = nav.id"
        >
          <span
            class="flex h-8 w-10 items-center justify-center rounded-xl transition"
            :class="bottomTab === nav.id ? 'bg-[#fdecec]' : ''"
          >
            <svg
              v-if="nav.id === 'radar'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-5 w-5"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="8" />
              <circle cx="12" cy="12" r="3" />
              <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
            </svg>
            <svg
              v-else-if="nav.id === 'demand'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-5 w-5"
              aria-hidden="true"
            >
              <path d="M3 17l6-6 4 4 8-8" />
              <path d="M15 7h6v6" />
            </svg>
            <svg
              v-else-if="nav.id === 'favorites'"
              viewBox="0 0 24 24"
              :fill="bottomTab === nav.id ? 'currentColor' : 'none'"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-5 w-5"
              aria-hidden="true"
            >
              <path d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z" />
            </svg>
            <svg
              v-else
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-5 w-5"
              aria-hidden="true"
            >
              <circle cx="12" cy="8" r="4" />
              <path d="M4 21a8 8 0 0 1 16 0" />
            </svg>
          </span>
          {{ nav.label }}
        </button>
      </div>
    </nav>
  </div>
</template>

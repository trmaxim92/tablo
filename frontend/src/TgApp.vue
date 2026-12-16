<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { fetchCatalog, fetchSchedule } from "./api";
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
  min: number;
  max: number;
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
  endTime: string;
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

type Tab = "all" | "airports" | "events";
type BottomTab = "radar" | "favorites" | "profile";
type EventRange = "48h" | "today" | "tomorrow" | "7d";

const FAVORITES_KEY = "avio_tg_favorites_v1";
const CITY_KEY = "avio_tg_city";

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

let loadSeq = 0;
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
  { id: "favorites", label: "Избранное" },
  { id: "profile", label: "Профиль" },
];

const cities = computed(() => catalog.value?.cities ?? []);
const currentCity = computed<CityInfo | null>(
  () => cities.value.find((city) => city.id === cityId.value) ?? cities.value[0] ?? null,
);
const timezone = computed(() => currentCity.value?.timezone || "Europe/Moscow");
const cityName = computed(() => currentCity.value?.name || "Город");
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
  const locations = currentCity.value?.kinds.find((kind) => kind.kind === "plane")?.locations ?? [];
  const entries = locations.map((location) => ({
    id: location.id,
    name: location.name,
    code: location.code,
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
    return (
      card.windowMs >= now - 15 * 60 * 1000 && card.windowMs <= now + 48 * 3600 * 1000
    );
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
      let min = 0;
      let max = 0;
      let covered = 0;
      for (const flight of bucket) {
        const value = passengerEstimate(flight);
        if (value && typeof value.expected === "number") {
          estimate += value.expected;
          min += value.min;
          max += value.max;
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
        min,
        max,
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
  const min = estimate?.min ?? 0;
  const max = estimate?.max ?? 0;
  const endsAt = typeof details.ends_at === "string" ? details.ends_at : "";
  const endPrecision = typeof details.end_precision === "string" ? details.end_precision : "";
  const startPrecision = typeof details.start_precision === "string" ? details.start_precision : "";
  const scope = estimate?.scope ?? "";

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
  const venue = typeof details.venue === "string" && details.venue ? details.venue : item.place || "";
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
    min,
    max,
    hasEstimate: Boolean(estimate),
    title: item.title,
    metaLine: metaParts.join(" · "),
    address,
    endTime,
    scope,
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

    const [flightResponses, eventTodayResponse] = await Promise.all([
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
    ]);
    if (seq !== loadSeq) return;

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
        const fallback = nearestAvailableDate(
          [eventTodayResponse.meta.available_dates],
          today,
        );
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
  const venue = card.metaLine.split(" · ")[0] || "";
  return {
    id: `event:${cityId.value}:${card.item.uid}`,
    type: "event",
    cityName: cityName.value,
    title: card.title,
    subtitle: `${card.dateLabel}, ${card.windowLabel}${venue ? ` · ${venue}` : ""}`,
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
  if (item.incomplete) return "text-[#b37a1f]";
  if (item.peak) return "text-[#7452d6]";
  return "text-[#1d9a63]";
}

function windowBarClass(item: FlightWindow): string {
  if (item.incomplete) return "bg-[#d9a441]";
  if (item.peak) return "bg-[#8b6be0]";
  return "bg-[#2fa36b]";
}

function windowPillClass(item: FlightWindow): string {
  if (item.incomplete) return "bg-[#fff4d9] text-[#a66c12] border-[#f3dfae]";
  if (item.peak) return "bg-[#f1ecff] text-[#6c4bc9] border-[#ddd2fb]";
  return "bg-[#e9f7ef] text-[#1d7a51] border-[#c9ecd8]";
}

function windowCardClass(item: FlightWindow): string {
  if (item.incomplete || item.peak) return "border-[#e7dffa]";
  return "border-[#ebe4dc]";
}

function windowStatusText(item: FlightWindow): string {
  if (item.incomplete) return "неполная оценка";
  return item.peak ? "пик" : "спокойно";
}

function windowNote(item: FlightWindow): string {
  return item.incomplete ? "данные требуют проверки" : updatedLabel.value;
}

function airportSub(entry: { count: number; total: number; incomplete: boolean; peak: number }): string {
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
  return card.isPeak ? "text-[#7452d6]" : "text-[#e85540]";
}

function eventBar(card: EventCard): string {
  return card.isPeak ? "bg-[#8b6be0]" : "bg-[#ff6b57]";
}

function eventPill(card: EventCard): string {
  return card.isPeak
    ? "bg-[#f1ecff] text-[#6c4bc9] border-[#ddd2fb]"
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
  if (refreshing.value) return;
  void loadData(true);
}

function formatFavoriteDate(): string {
  return dateFull(todayKey(timezone.value));
}

onMounted(() => {
  try {
    telegram?.ready?.();
    telegram?.expand?.();
    const supports = (version: string): boolean =>
      Boolean(telegram?.isVersionAtLeast?.(version));
    if (supports("6.1")) {
      telegram?.setHeaderColor?.("#f7f4f0");
      telegram?.setBackgroundColor?.("#f7f4f0");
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
    if (document.visibilityState === "visible" && !refreshing.value && bottomTab.value === "radar") {
      void loadData(true);
    }
  }, 60000);
  void bootstrap();
});

onBeforeUnmount(() => {
  if (tickTimer !== undefined) window.clearInterval(tickTimer);
  if (refreshTimer !== undefined) window.clearInterval(refreshTimer);
  if (toastTimer !== undefined) window.clearTimeout(toastTimer);
});
</script>

<template>
  <div class="relative min-h-[100dvh] bg-[#f7f4f0] text-[#241f1c] antialiased">
    <div class="tg-dots-bg pointer-events-none fixed inset-0"></div>
    <div class="relative mx-auto flex min-h-[100dvh] w-full max-w-[430px] flex-col pb-28">
      <!-- Радар -->
      <template v-if="bottomTab === 'radar'">
        <header
          class="flex items-start justify-between gap-3 px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]"
        >
          <button
            type="button"
            class="flex min-w-0 items-start gap-3 text-left focus-visible:outline-none"
            @click="cityPickerOpen = true"
          >
            <span
              class="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-[#ff6b57] text-white shadow-[0_8px_20px_-8px_rgba(255,107,87,0.8)]"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-5 w-5"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="8" />
                <circle cx="12" cy="12" r="3" />
                <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
              </svg>
            </span>
            <span class="min-w-0">
              <span
                class="flex items-center gap-1.5 text-[22px] font-bold leading-tight tracking-tight text-[#241f1c]"
              >
                <span class="truncate">{{ cityName }}</span>
                <span class="text-[#ff6b57]">·</span>
                <span>Радар</span>
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  class="h-3.5 w-3.5 text-[#a89c92]"
                  aria-hidden="true"
                >
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </span>
              <span
                class="mt-0.5 block text-[10px] font-semibold uppercase tracking-[0.18em] text-[#a89c92]"
              >
                Telegram · {{ telegramLabel }}
              </span>
              <span class="mt-1.5 flex items-center gap-1.5 text-[11px] text-[#91867d]">
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="loading ? 'animate-pulse bg-[#c9bfb5]' : 'bg-[#2fa36b]'"
                ></span>
                {{ updatedLabel }}
              </span>
            </span>
          </button>
          <button
            type="button"
            aria-label="Обновить данные"
            :disabled="refreshing"
            class="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-[#e7ded5] bg-white text-[#5d554e] shadow-sm transition active:scale-95 disabled:opacity-50"
            @click="refresh"
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-5 w-5"
              :class="{ 'animate-spin': refreshing }"
              aria-hidden="true"
            >
              <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />
            </svg>
          </button>
        </header>

        <!-- Сводка: события -->
        <section
          v-if="activeTab === 'events' && nearestEvent"
          class="mx-4 rounded-2xl border border-[#ffd4cc] bg-[#fff4f1] px-4 py-3"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div
                class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#e85540]"
              >
                {{ nearestEvent.peak ? "Ближайший пик выхода" : "Ближайшее событие" }}
              </div>
              <div class="mt-0.5 text-[11px] font-medium text-[#a89c92]">
                {{ dateShort(nearestEvent.card.dateKey) }}
              </div>
              <div class="mt-0.5 flex items-baseline gap-2">
                <span class="font-mono text-2xl font-bold tracking-tight text-[#241f1c]">
                  {{ nearestEvent.card.windowLabel === "Весь день" ? "Весь день" : nearestEvent.card.windowLabel.split("–")[0] }}
                </span>
                <span class="truncate text-sm font-semibold text-[#4c443d]">
                  {{ nearestEvent.card.title }}
                </span>
              </div>
            </div>
            <div class="shrink-0 text-right">
              <div
                class="font-mono text-2xl font-bold leading-tight"
                :class="nearestEvent.peak ? 'text-[#7452d6]' : 'text-[#ff6b57]'"
              >
                {{ nearestEvent.card.hasEstimate ? `≈${formatNumber(nearestEvent.card.expected)}` : "≈ —" }}
              </div>
              <div class="text-[10px] text-[#91867d]">
                {{ nearestEvent.card.exitWindow ? "зрителей" : attendanceScopeLabel(nearestEvent.card.scope) }}
              </div>
            </div>
          </div>
        </section>

        <!-- Сводка: окна аэропортов -->
        <section
          v-else-if="activeTab !== 'events' && nearestWindow"
          class="mx-4 rounded-2xl border border-[#ffd4cc] bg-[#fff4f1] px-4 py-3"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div
                class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#e85540]"
              >
                Ближайшее окно
              </div>
              <div class="mt-1 flex items-baseline gap-2">
                <span class="font-mono text-2xl font-bold tracking-tight text-[#241f1c]">
                  {{ formatMinutes(nearestWindow.slotStart) }}
                </span>
                <span class="truncate text-sm font-semibold text-[#4c443d]">
                  {{ nearestWindow.locationName }}
                </span>
              </div>
            </div>
            <div class="shrink-0 text-right">
              <div
                class="font-mono text-2xl font-bold leading-tight"
                :class="windowToneClass(nearestWindow)"
              >
                {{ estimateText(nearestWindow) }}
              </div>
              <div class="text-[10px] text-[#91867d]">
                {{ nearestWindow.incomplete ? "неполная оценка" : "чел." }}
              </div>
            </div>
          </div>
        </section>

        <nav class="mt-4 flex items-stretch border-b border-[#e8e0d8] px-3">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            class="relative flex flex-1 items-center justify-center gap-1.5 pb-2.5 pt-1.5 text-xs font-semibold transition"
            :class="activeTab === tab.id ? 'text-[#e85540]' : 'text-[#91867d]'"
            @click="activeTab = tab.id"
          >
            <svg
              v-if="tab.id === 'all'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <path d="M4 6h16M4 12h16M4 18h10" />
            </svg>
            <svg
              v-else-if="tab.id === 'airports'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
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
              v-else
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <rect x="3" y="5" width="18" height="16" rx="3" />
              <path d="M8 3v4M16 3v4M3 10h18" />
            </svg>
            {{ tab.label }}
            <span
              v-if="activeTab === tab.id"
              class="absolute inset-x-3 bottom-0 h-0.5 rounded-full bg-[#ff6b57]"
            ></span>
          </button>
        </nav>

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
                  ? 'border-[#ff8b7b] bg-[#fff0ec] text-[#241f1c]'
                  : 'border-[#e8e0d8] bg-white text-[#5d554e]'
              "
              @click="airportFilter = 'all'"
            >
              <div class="text-xs font-bold">Все</div>
              <div class="mt-0.5 text-[10px] text-[#91867d]">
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
                  ? 'border-[#ff8b7b] bg-[#fff0ec] text-[#241f1c]'
                  : 'border-[#e8e0d8] bg-white text-[#5d554e]'
              "
              @click="airportFilter = entry.id"
            >
              <div class="text-xs font-bold">{{ entry.name }}</div>
              <div class="mt-0.5 text-[10px] text-[#91867d]">{{ airportSub(entry) }}</div>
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
              class="h-10 rounded-xl border text-xs font-semibold transition"
              :class="
                eventRange === range.id
                  ? 'border-[#ff8b7b] bg-[#fff0ec] text-[#e85540]'
                  : 'border-[#e8e0d8] bg-white text-[#7b7168]'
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
              class="h-36 animate-pulse rounded-2xl border border-[#eee6de] bg-white"
            ></div>
          </div>

          <div
            v-else-if="error"
            class="rounded-2xl border border-[#ffd4cc] bg-[#fff4f1] p-4 text-center"
          >
            <p class="text-sm text-[#c23f2e]">{{ error }}</p>
            <button
              type="button"
              class="mt-3 inline-flex h-9 items-center rounded-xl bg-[#ff6b57] px-4 text-xs font-semibold text-white"
              @click="bootstrap"
            >
              Повторить
            </button>
          </div>

          <template v-else>
            <template v-if="activeTab === 'all' || activeTab === 'airports'">
              <div
                v-if="!visibleWindows.length"
                class="rounded-2xl border border-[#ebe4dc] bg-white p-6 text-center text-sm text-[#91867d]"
              >
                На {{ flightsDate ? dateFull(flightsDate) : "сегодня" }} прилётов нет.
              </div>
              <article
                v-for="item in visibleWindows"
                :key="item.id"
                class="relative overflow-hidden rounded-2xl border bg-white p-4 pl-5 shadow-[0_10px_30px_-24px_rgba(36,31,28,0.35)]"
                :class="windowCardClass(item)"
              >
                <span class="absolute inset-y-0 left-0 w-1" :class="windowBarClass(item)"></span>
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div
                      class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#a89c92]"
                    >
                      Окно
                    </div>
                    <div
                      class="mt-0.5 font-mono text-[26px] font-bold leading-tight tracking-tight text-[#241f1c]"
                    >
                      {{ item.label }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div
                      class="font-mono text-[26px] font-bold leading-none"
                      :class="windowToneClass(item)"
                    >
                      {{ estimateText(item) }}
                    </div>
                    <div class="mt-1 text-[10px] leading-tight text-[#91867d]">
                      {{ item.incomplete ? "неполная оценка" : "по вместимости" }}
                    </div>
                  </div>
                </div>
                <div class="mt-3 flex items-end justify-between gap-3">
                  <div class="min-w-0">
                    <div class="truncate text-[17px] font-bold text-[#241f1c]">
                      {{ item.locationName }}
                    </div>
                    <div class="mt-0.5 text-xs text-[#91867d]">
                      {{ item.flights.length }}
                      {{ plural(item.flights.length, "рейс", "рейса", "рейсов") }} · выход
                      пассажиров
                    </div>
                    <div class="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px]">
                      <span
                        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide"
                        :class="windowPillClass(item)"
                      >
                        <span class="h-1.5 w-1.5 rounded-full bg-current"></span>
                        {{ windowStatusText(item) }}
                      </span>
                      <span class="text-[#a89c92]">{{ windowNote(item) }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    :aria-label="isFavorite(item.id) ? 'Убрать из избранного' : 'В избранное'"
                    class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#eee6de] bg-[#faf7f4] transition active:scale-90"
                    :class="isFavorite(item.id) ? 'text-[#ff6b57]' : 'text-[#a89c92]'"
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
                <h2 class="text-sm font-bold text-[#241f1c]">События</h2>
                <span class="text-[11px] text-[#a89c92]">ближайшие</span>
              </div>
              <div
                v-if="!filteredEventCards.length"
                class="rounded-2xl border border-[#ebe4dc] bg-white p-6 text-center text-sm text-[#91867d]"
              >
                Событий за выбранный период нет.
              </div>
              <article
                v-for="card in filteredEventCards"
                :key="card.id"
                class="relative overflow-hidden rounded-2xl border border-[#ebe4dc] bg-white p-4 pl-5 shadow-[0_10px_30px_-24px_rgba(36,31,28,0.35)]"
              >
                <span class="absolute inset-y-0 left-0 w-1" :class="eventBar(card)"></span>
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div
                      class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#e85540]"
                    >
                      {{ eventTopLabel(card) }}
                    </div>
                    <div class="mt-0.5 text-[11px] font-medium text-[#a89c92]">
                      {{ card.dateLabel }}
                    </div>
                    <div
                      class="mt-0.5 font-mono text-[26px] font-bold leading-tight tracking-tight text-[#241f1c]"
                    >
                      {{ card.windowLabel }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div
                      class="font-mono text-[26px] font-bold leading-none"
                      :class="eventAccent(card)"
                    >
                      {{ card.hasEstimate ? `≈ ${formatNumber(card.expected)}` : "≈ —" }}
                    </div>
                    <div class="mt-1 max-w-[86px] text-[10px] leading-tight text-[#91867d]">
                      {{ eventEstimateCaption(card) }}
                    </div>
                  </div>
                </div>

                <div class="mt-3 flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <h3 class="text-[16px] font-bold leading-snug text-[#241f1c]">
                      {{ card.title }}
                    </h3>
                    <p v-if="card.metaLine" class="mt-1 text-xs leading-relaxed text-[#7b7168]">
                      {{ card.metaLine }}
                    </p>
                    <p
                      v-if="card.address"
                      class="mt-1.5 flex items-start gap-1.5 text-xs leading-relaxed text-[#5d554e]"
                    >
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                        class="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#ff6b57]"
                        aria-hidden="true"
                      >
                        <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" />
                        <circle cx="12" cy="10" r="2.5" />
                      </svg>
                      <span>{{ card.address }}</span>
                    </p>
                    <div class="mt-2.5 text-[11px] leading-relaxed text-[#7b7168]">
                      <span class="font-semibold text-[#4c443d]">{{ eventAudienceLine(card) }}</span>
                      <span v-if="eventRangeLine(card)" class="ml-1.5 text-[#a89c92]">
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
                      <span class="text-[#a89c92]">{{ updatedLabel }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    :aria-label="
                      isFavorite(`event:${cityId}:${card.item.uid}`)
                        ? 'Убрать из избранного'
                        : 'В избранное'
                    "
                    class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#eee6de] bg-[#faf7f4] transition active:scale-90"
                    :class="
                      isFavorite(`event:${cityId}:${card.item.uid}`)
                        ? 'text-[#ff6b57]'
                        : 'text-[#a89c92]'
                    "
                    @click="toggleFavorite(eventFavorite(card))"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      :fill="
                        isFavorite(`event:${cityId}:${card.item.uid}`) ? 'currentColor' : 'none'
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
                    class="inline-flex h-10 items-center justify-center gap-1.5 rounded-xl border border-[#eee6de] bg-white text-xs font-semibold text-[#5d554e] transition active:scale-[0.98]"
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
                    class="inline-flex h-10 items-center justify-center gap-1.5 rounded-xl border border-[#ffb3a7] bg-[#fff4f1] text-xs font-semibold text-[#e85540] transition active:scale-[0.98] disabled:opacity-40"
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

      <!-- Избранное -->
      <template v-else-if="bottomTab === 'favorites'">
        <header class="px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]">
          <h1 class="text-[22px] font-bold tracking-tight text-[#241f1c]">Избранное</h1>
          <p class="mt-1 text-xs text-[#91867d]">
            Окна аэропортов и события, отмеченные звёздочкой
          </p>
        </header>
        <div class="space-y-3 px-4">
          <div
            v-if="!favorites.length"
            class="rounded-2xl border border-[#ebe4dc] bg-white p-6 text-center"
          >
            <div
              class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#fff0ec] text-[#ff6b57]"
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
            <p class="mt-3 text-sm font-semibold text-[#4c443d]">Пока пусто</p>
            <p class="mt-1 text-xs leading-relaxed text-[#91867d]">
              Нажмите на звёздочку в карточке окна или события — оно появится здесь.
            </p>
          </div>
          <article
            v-for="item in favorites"
            :key="item.id"
            class="rounded-2xl border border-[#ebe4dc] bg-white p-4 shadow-[0_10px_30px_-24px_rgba(36,31,28,0.35)]"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0">
                <div
                  class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#a89c92]"
                >
                  {{ item.cityName }} · {{ item.type === "window" ? "Окно" : "Событие" }}
                </div>
                <div class="mt-1 text-sm font-bold text-[#241f1c]">{{ item.title }}</div>
                <div class="mt-0.5 text-xs text-[#7b7168]">{{ item.subtitle }}</div>
                <div class="mt-1.5 text-[11px] text-[#a89c92]">{{ item.meta }}</div>
              </div>
              <div class="flex shrink-0 flex-col items-end gap-2">
                <div class="font-mono text-xl font-bold text-[#e85540]">{{ item.estimate }}</div>
                <button
                  type="button"
                  aria-label="Убрать из избранного"
                  class="flex h-9 w-9 items-center justify-center rounded-xl border border-[#eee6de] bg-[#faf7f4] text-[#ff6b57] transition active:scale-90"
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
          <h1 class="text-[22px] font-bold tracking-tight text-[#241f1c]">Профиль</h1>
          <p class="mt-1 text-xs text-[#91867d]">Avio · Telegram Mini App</p>
        </header>
        <div class="space-y-3 px-4">
          <section class="rounded-2xl border border-[#ebe4dc] bg-white p-4">
            <div class="flex items-center gap-3">
              <img
                v-if="user?.photo_url"
                :src="user.photo_url"
                alt=""
                class="h-12 w-12 rounded-2xl object-cover"
              />
              <div
                v-else
                class="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#fff0ec] text-base font-bold text-[#ff6b57]"
              >
                {{ (user?.first_name || "A").slice(0, 1) }}
              </div>
              <div class="min-w-0">
                <div class="truncate text-base font-bold text-[#241f1c]">
                  {{
                    [user?.first_name, user?.last_name].filter(Boolean).join(" ") || "Гость"
                  }}
                </div>
                <div class="truncate text-xs text-[#91867d]">
                  {{ user?.username ? `@${user.username}` : "Открыто вне Telegram" }}
                </div>
              </div>
            </div>
          </section>

          <section class="rounded-2xl border border-[#ebe4dc] bg-white p-4">
            <div class="text-[10px] font-bold uppercase tracking-[0.16em] text-[#a89c92]">
              Город
            </div>
            <div class="mt-2.5 flex flex-wrap gap-2">
              <button
                v-for="city in cities"
                :key="city.id"
                type="button"
                class="inline-flex h-9 items-center gap-1.5 rounded-full border px-3.5 text-xs font-semibold transition"
                :class="
                  city.id === cityId
                    ? 'border-[#ff8b7b] bg-[#fff0ec] text-[#e85540]'
                    : 'border-[#e8e0d8] bg-[#faf7f4] text-[#7b7168]'
                "
                @click="chooseCityFromProfile(city.id)"
              >
                {{ city.name }}
              </button>
            </div>
            <div class="mt-3 flex items-center justify-between text-xs text-[#91867d]">
              <span>Часовой пояс</span>
              <span class="font-mono text-[#5d554e]">{{ timezone }}</span>
            </div>
          </section>

          <section class="grid grid-cols-3 gap-2">
            <div class="rounded-2xl border border-[#ebe4dc] bg-white p-3 text-center">
              <div class="font-mono text-xl font-bold text-[#241f1c]">{{ windows.length }}</div>
              <div class="mt-0.5 text-[10px] text-[#a89c92]">окон</div>
            </div>
            <div class="rounded-2xl border border-[#ebe4dc] bg-white p-3 text-center">
              <div class="font-mono text-xl font-bold text-[#241f1c]">{{ events.length }}</div>
              <div class="mt-0.5 text-[10px] text-[#a89c92]">событий</div>
            </div>
            <div class="rounded-2xl border border-[#ebe4dc] bg-white p-3 text-center">
              <div class="font-mono text-xl font-bold text-[#e85540]">{{ favorites.length }}</div>
              <div class="mt-0.5 text-[10px] text-[#a89c92]">в избранном</div>
            </div>
          </section>

          <section class="overflow-hidden rounded-2xl border border-[#ebe4dc] bg-white">
            <a
              href="/"
              class="flex items-center justify-between border-b border-[#f1eae3] px-4 py-3.5 text-sm font-medium text-[#4c443d] active:bg-[#faf7f4]"
            >
              Открыть полное табло
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 text-[#a89c92]"
                aria-hidden="true"
              >
                <path d="m9 18 6-6-6-6" />
              </svg>
            </a>
            <a
              href="/api/docs"
              target="_blank"
              rel="noopener noreferrer"
              class="flex items-center justify-between px-4 py-3.5 text-sm font-medium text-[#4c443d] active:bg-[#faf7f4]"
            >
              Документация API
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 text-[#a89c92]"
                aria-hidden="true"
              >
                <path d="m9 18 6-6-6-6" />
              </svg>
            </a>
          </section>
          <p class="px-1 text-center text-[11px] text-[#b3a89f]">
            {{ formatFavoriteDate() }} · данные обновляются автоматически
          </p>
        </div>
      </template>
    </div>

    <!-- Выбор города -->
    <div
      v-if="cityPickerOpen"
      class="fixed inset-0 z-50 bg-[#241f1c]/40 backdrop-blur-sm"
      @click.self="cityPickerOpen = false"
    >
      <div
        class="absolute inset-x-0 bottom-0 mx-auto max-w-[430px] rounded-t-3xl border-t border-[#eee6de] bg-white px-4 pb-[max(18px,env(safe-area-inset-bottom))] pt-3 shadow-2xl"
      >
        <div class="mx-auto h-1 w-10 rounded-full bg-[#e2d9d0]"></div>
        <div class="mt-3 flex items-center justify-between px-1">
          <h2 class="text-base font-bold text-[#241f1c]">Выберите город</h2>
          <button
            type="button"
            aria-label="Закрыть"
            class="flex h-8 w-8 items-center justify-center rounded-lg text-[#91867d] active:bg-[#faf7f4]"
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
                ? 'border-[#ff8b7b] bg-[#fff0ec]'
                : 'border-[#e8e0d8] bg-[#faf7f4]'
            "
            @click="chooseCity(city.id)"
          >
            <div
              class="text-sm font-bold"
              :class="city.id === cityId ? 'text-[#e85540]' : 'text-[#241f1c]'"
            >
              {{ city.name }}
            </div>
            <div class="mt-0.5 text-[10px] font-medium uppercase tracking-wide text-[#a89c92]">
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
      class="fixed bottom-24 left-1/2 z-50 -translate-x-1/2 rounded-full bg-[#241f1c] px-4 py-2 text-xs font-semibold text-white shadow-lg"
    >
      {{ toast }}
    </div>

    <!-- Нижняя навигация -->
    <nav
      class="fixed bottom-0 left-1/2 z-40 w-full max-w-[430px] -translate-x-1/2 border-t border-[#e8e0d8] bg-white/95 backdrop-blur-xl"
    >
      <div class="grid grid-cols-3 px-3 pb-[max(8px,env(safe-area-inset-bottom))] pt-2">
        <button
          v-for="nav in navItems"
          :key="nav.id"
          type="button"
          class="flex flex-col items-center gap-1 rounded-xl py-1 text-[10px] font-semibold transition"
          :class="bottomTab === nav.id ? 'text-[#e85540]' : 'text-[#a89c92]'"
          @click="bottomTab = nav.id"
        >
          <span
            class="flex h-8 w-10 items-center justify-center rounded-xl transition"
            :class="bottomTab === nav.id ? 'bg-[#fff0ec]' : ''"
          >
            <svg
              v-if="nav.id === 'radar'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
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
              v-else-if="nav.id === 'favorites'"
              viewBox="0 0 24 24"
              :fill="bottomTab === nav.id ? 'currentColor' : 'none'"
              stroke="currentColor"
              stroke-width="1.8"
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
              stroke-width="1.8"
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

<style scoped>
.tg-dots-bg {
  background-image: radial-gradient(rgba(255, 107, 87, 0.12) 1px, transparent 1px);
  background-size: 22px 22px;
  -webkit-mask-image: linear-gradient(to bottom, #000 0%, rgba(0, 0, 0, 0.35) 45%, transparent 80%);
  mask-image: linear-gradient(to bottom, #000 0%, rgba(0, 0, 0, 0.35) 45%, transparent 80%);
}
</style>

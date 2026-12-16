<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { fetchCatalog, fetchSchedule } from "./api";
import type { AttendanceEstimate, CitiesResponse, CityInfo, ScheduleItem } from "./types";
import {
  attendanceScopeLabel,
  dateFull,
  eventMetaLine,
  formatAge,
  formatEventEnd,
  formatEventStart,
  plural,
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

const FAVORITES_KEY = "avio_tg_favorites_v1";
const CITY_KEY = "avio_tg_city";

const telegram = (
  window as unknown as { Telegram?: { WebApp?: TelegramWebApp } }
).Telegram?.WebApp;

const catalog = ref<CitiesResponse | null>(null);
const cityId = ref("");
const bottomTab = ref<BottomTab>("radar");
const activeTab = ref<Tab>("all");
const loading = ref(true);
const refreshing = ref(false);
const error = ref("");
const windows = ref<FlightWindow[]>([]);
const events = ref<ScheduleItem[]>([]);
const flightsDate = ref("");
const eventsDate = ref("");
const lastUpdatedAt = ref<Date | null>(null);
const cityPickerOpen = ref(false);
const user = ref<TelegramUser | null>(telegram?.initDataUnsafe?.user ?? null);
const nowTick = ref(Date.now());
const favorites = ref<FavoriteItem[]>(loadFavorites());

let loadSeq = 0;
let tickTimer: number | undefined;
let refreshTimer: number | undefined;

const tabs: ReadonlyArray<{ id: Tab; label: string }> = [
  { id: "all", label: "Все" },
  { id: "airports", label: "Аэропорты" },
  { id: "events", label: "События" },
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
  return windows.value.find((entry) => entry.slotStart + 30 > nowMinutes) ?? windows.value[windows.value.length - 1];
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

    const [flightResponses, eventResponse] = await Promise.all([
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

    let eventDate = today;
    let eventItems = eventResponse?.items ?? [];
    if (eventKind && eventItems.length === 0 && eventResponse) {
      const fallback = nearestAvailableDate([eventResponse.meta.available_dates], today);
      if (fallback && fallback !== today) {
        eventDate = fallback;
        const retry = await fetchSchedule({
          city: city.id,
          kind: "event",
          date: fallback,
          limit: 500,
        });
        if (seq !== loadSeq) return;
        eventItems = retry.items;
      }
    }

    flightsDate.value = flightDate;
    eventsDate.value = eventDate;
    windows.value = buildWindows(city, flightDate, byLocation);
    events.value = eventItems;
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
  windows.value = [];
  events.value = [];
  lastUpdatedAt.value = null;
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
  windows.value = [];
  events.value = [];
  lastUpdatedAt.value = null;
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

function eventFavorite(item: ScheduleItem): FavoriteItem {
  const estimate = eventEstimate(item);
  const venue = eventVenue(item);
  return {
    id: `event:${cityId.value}:${item.uid}`,
    type: "event",
    cityName: cityName.value,
    title: item.title,
    subtitle: `${eventTimeLabel(item)}${venue ? ` · ${venue}` : ""}`,
    estimate: estimate ? `≈ ${formatNumber(estimate.expected)}` : "—",
    meta: estimate ? `оценка · ${attendanceScopeLabel(estimate.scope)}` : "нет оценки",
  };
}

function estimateText(item: FlightWindow): string {
  return item.hasEstimate ? `≈ ${formatNumber(item.estimate)}` : "≈ —";
}

function windowAccent(item: FlightWindow): string {
  return item.incomplete || item.peak ? "text-[#b69cff]" : "text-[#86e08b]";
}

function windowBar(item: FlightWindow): string {
  return item.incomplete || item.peak ? "bg-[#b69cff]" : "bg-[#86e08b]";
}

function windowBorder(item: FlightWindow): string {
  return item.incomplete || item.peak
    ? "border-[#b69cff]/25"
    : "border-white/10";
}

function windowStatusText(item: FlightWindow): string {
  if (item.incomplete) return "неполная оценка";
  return item.peak ? "пик" : "спокойно";
}

function windowNote(item: FlightWindow): string {
  return item.incomplete ? "данные требуют проверки" : updatedLabel.value;
}

function eventTimeLabel(item: ScheduleItem): string {
  const start = formatEventStart(item, timezone.value);
  const end = formatEventEnd(item, timezone.value);
  return end ? `${start} · ${end}` : start;
}

function eventVenue(item: ScheduleItem): string {
  const venue = typeof item.details?.venue === "string" ? item.details.venue : item.place || "";
  const address =
    typeof item.details?.venue_address === "string" ? item.details.venue_address : "";
  if (venue && address) return `${venue} · ${address}`;
  return venue || address;
}

function eventMeta(item: ScheduleItem): string {
  return eventMetaLine(item);
}

function eventEstimateText(item: ScheduleItem): string {
  const estimate = eventEstimate(item);
  return estimate ? `≈ ${formatNumber(estimate.expected)}` : "—";
}

function eventScope(item: ScheduleItem): string {
  const estimate = eventEstimate(item);
  return estimate ? attendanceScopeLabel(estimate.scope) : "нет данных";
}

function eventDateLabel(): string {
  if (!eventsDate.value) return "";
  return eventsDate.value === todayKey(timezone.value) ? "сегодня" : dateFull(eventsDate.value);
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
      telegram?.setHeaderColor?.("#07080a");
      telegram?.setBackgroundColor?.("#07080a");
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
});
</script>

<template>
  <div class="relative min-h-[100dvh] bg-[#07080a] text-slate-100 antialiased">
    <div class="tg-grid-bg pointer-events-none fixed inset-0"></div>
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
              class="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[#f5c451]/25 bg-[#f5c451]/10 text-[#f5c451]"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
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
                class="flex items-center gap-1.5 text-[22px] font-bold leading-tight tracking-tight text-white"
              >
                <span class="truncate">{{ cityName }}</span>
                <span class="text-[#f5c451]">·</span>
                <span>Радар</span>
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  class="h-3.5 w-3.5 text-slate-500"
                  aria-hidden="true"
                >
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </span>
              <span
                class="mt-0.5 block text-[10px] font-medium uppercase tracking-[0.18em] text-slate-500"
              >
                Telegram · {{ telegramLabel }}
              </span>
              <span class="mt-1.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="loading ? 'animate-pulse bg-slate-500' : 'bg-emerald-400'"
                ></span>
                {{ updatedLabel }}
              </span>
            </span>
          </button>
          <button
            type="button"
            aria-label="Обновить данные"
            :disabled="refreshing"
            class="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-white/10 bg-[#111317] text-slate-300 transition active:scale-95 disabled:opacity-50"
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

        <section
          v-if="nearestWindow"
          class="mx-4 rounded-2xl border border-[#f5c451]/20 bg-[#101114] px-4 py-3"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div
                class="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500"
              >
                Ближайшее окно
              </div>
              <div class="mt-1 flex items-baseline gap-2">
                <span class="font-mono text-2xl font-bold tracking-tight text-white">
                  {{ formatMinutes(nearestWindow.slotStart) }}
                </span>
                <span class="truncate text-sm font-medium text-slate-300">
                  {{ nearestWindow.locationName }}
                </span>
              </div>
            </div>
            <div class="shrink-0 text-right">
              <div
                class="font-mono text-2xl font-bold leading-tight"
                :class="windowAccent(nearestWindow)"
              >
                {{ estimateText(nearestWindow) }}
              </div>
              <div
                class="text-[10px]"
                :class="nearestWindow.incomplete ? 'text-[#b69cff]' : 'text-slate-500'"
              >
                {{ nearestWindow.incomplete ? "неполная оценка" : "по вместимости" }}
              </div>
            </div>
          </div>
        </section>

        <nav class="mt-4 flex items-stretch border-b border-white/5 px-3">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            class="relative flex flex-1 items-center justify-center gap-1.5 pb-2.5 pt-1.5 text-xs font-medium transition"
            :class="activeTab === tab.id ? 'text-[#f5c451]' : 'text-slate-500'"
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
              class="absolute inset-x-3 bottom-0 h-0.5 rounded-full bg-[#f5c451]"
            ></span>
          </button>
        </nav>

        <div class="mt-3 flex-1 space-y-3 px-4">
          <div v-if="loading" class="space-y-3" role="status" aria-label="Загрузка">
            <div
              v-for="index in 3"
              :key="index"
              class="h-36 animate-pulse rounded-2xl border border-white/5 bg-[#101114]"
            ></div>
          </div>

          <div
            v-else-if="error"
            class="rounded-2xl border border-rose-400/20 bg-rose-400/10 p-4 text-center"
          >
            <p class="text-sm text-rose-100">{{ error }}</p>
            <button
              type="button"
              class="mt-3 inline-flex h-9 items-center rounded-xl border border-white/10 bg-white/5 px-4 text-xs font-medium text-white"
              @click="bootstrap"
            >
              Повторить
            </button>
          </div>

          <template v-else>
            <template v-if="activeTab === 'all' || activeTab === 'airports'">
              <div
                v-if="!windows.length"
                class="rounded-2xl border border-white/10 bg-[#101114] p-6 text-center text-sm text-slate-400"
              >
                На {{ flightsDate ? dateFull(flightsDate) : "сегодня" }} прилётов нет.
              </div>
              <article
                v-for="item in windows"
                :key="item.id"
                class="relative overflow-hidden rounded-2xl border bg-[#101114] p-4 pl-5"
                :class="windowBorder(item)"
              >
                <span class="absolute inset-y-0 left-0 w-1" :class="windowBar(item)"></span>
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div
                      class="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500"
                    >
                      Окно
                    </div>
                    <div
                      class="mt-0.5 font-mono text-[26px] font-bold leading-tight tracking-tight text-white"
                    >
                      {{ item.label }}
                    </div>
                  </div>
                  <div class="shrink-0 text-right">
                    <div
                      class="font-mono text-[26px] font-bold leading-none"
                      :class="windowAccent(item)"
                    >
                      {{ estimateText(item) }}
                    </div>
                    <div
                      class="mt-1 text-[10px] leading-tight"
                      :class="item.incomplete ? 'text-[#b69cff]' : 'text-slate-500'"
                    >
                      {{ item.incomplete ? "неполная оценка" : "по вместимости" }}
                    </div>
                  </div>
                </div>
                <div class="mt-3 flex items-end justify-between gap-3">
                  <div class="min-w-0">
                    <div class="truncate text-[17px] font-bold text-white">
                      {{ item.locationName }}
                    </div>
                    <div class="mt-0.5 text-xs text-slate-400">
                      {{ item.flights.length }}
                      {{ plural(item.flights.length, "рейс", "рейса", "рейсов") }} · выход
                      пассажиров
                    </div>
                    <div class="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px]">
                      <span class="flex items-center gap-1.5">
                        <span
                          class="h-1.5 w-1.5 rounded-full"
                          :class="windowBar(item)"
                        ></span>
                        <span
                          class="font-semibold uppercase tracking-wide"
                          :class="windowAccent(item)"
                        >
                          {{ windowStatusText(item) }}
                        </span>
                      </span>
                      <span class="text-slate-600">·</span>
                      <span class="text-slate-500">{{ windowNote(item) }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    :aria-label="isFavorite(item.id) ? 'Убрать из избранного' : 'В избранное'"
                    class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/5 bg-white/[0.02] transition active:scale-90"
                    :class="isFavorite(item.id) ? 'text-[#f5c451]' : 'text-slate-500'"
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

            <template
              v-if="
                (activeTab === 'all' || activeTab === 'events') &&
                hasEventsKind &&
                (events.length || activeTab === 'events')
              "
            >
              <div
                v-if="activeTab === 'all'"
                class="flex items-center justify-between px-1 pt-2"
              >
                <h2 class="text-sm font-semibold text-white">События</h2>
                <span class="text-[11px] text-slate-500">{{ eventDateLabel() }}</span>
              </div>
              <div
                v-if="!events.length"
                class="rounded-2xl border border-white/10 bg-[#101114] p-6 text-center text-sm text-slate-400"
              >
                Событий на сегодня нет.
              </div>
              <article
                v-for="item in events"
                :key="item.uid"
                class="rounded-2xl border border-white/10 bg-[#101114] p-4"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div
                      class="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500"
                    >
                      Событие
                    </div>
                    <div class="mt-1 text-xs font-semibold text-[#f5c451]">
                      {{ eventTimeLabel(item) }}
                    </div>
                    <h3 class="mt-1 text-base font-bold leading-snug text-white">
                      {{ item.title }}
                    </h3>
                    <p v-if="eventVenue(item)" class="mt-1 text-xs leading-relaxed text-slate-400">
                      {{ eventVenue(item) }}
                    </p>
                    <div class="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px]">
                      <span class="flex items-center gap-1.5">
                        <span class="h-1.5 w-1.5 rounded-full bg-[#f5c451]"></span>
                        <span class="text-slate-400">{{ item.status_label }}</span>
                      </span>
                      <template v-if="eventMeta(item)">
                        <span class="text-slate-600">·</span>
                        <span class="text-slate-500">{{ eventMeta(item) }}</span>
                      </template>
                    </div>
                  </div>
                  <div class="flex shrink-0 flex-col items-end">
                    <div class="font-mono text-2xl font-bold leading-none text-[#f5c451]">
                      {{ eventEstimateText(item) }}
                    </div>
                    <div class="mt-1 text-[10px] text-slate-500">{{ eventScope(item) }}</div>
                    <button
                      type="button"
                      :aria-label="
                        isFavorite(`event:${cityId}:${item.uid}`)
                          ? 'Убрать из избранного'
                          : 'В избранное'
                      "
                      class="mt-4 flex h-9 w-9 items-center justify-center rounded-xl border border-white/5 bg-white/[0.02] transition active:scale-90"
                      :class="
                        isFavorite(`event:${cityId}:${item.uid}`)
                          ? 'text-[#f5c451]'
                          : 'text-slate-500'
                      "
                      @click="toggleFavorite(eventFavorite(item))"
                    >
                      <svg
                        viewBox="0 0 24 24"
                        :fill="isFavorite(`event:${cityId}:${item.uid}`) ? 'currentColor' : 'none'"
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
            </template>
          </template>
        </div>
      </template>

      <!-- Избранное -->
      <template v-else-if="bottomTab === 'favorites'">
        <header
          class="px-4 pb-3 pt-[max(14px,env(safe-area-inset-top))]"
        >
          <h1 class="text-[22px] font-bold tracking-tight text-white">Избранное</h1>
          <p class="mt-1 text-xs text-slate-500">
            Окна аэропортов и события, которые вы отметили звёздочкой
          </p>
        </header>
        <div class="space-y-3 px-4">
          <div
            v-if="!favorites.length"
            class="rounded-2xl border border-white/10 bg-[#101114] p-6 text-center"
          >
            <div
              class="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-[#f5c451]/20 bg-[#f5c451]/10 text-[#f5c451]"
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
            <p class="mt-3 text-sm text-slate-300">Пока пусто</p>
            <p class="mt-1 text-xs leading-relaxed text-slate-500">
              Нажмите на звёздочку в карточке окна или события — оно появится здесь.
            </p>
          </div>
          <article
            v-for="item in favorites"
            :key="item.id"
            class="rounded-2xl border border-white/10 bg-[#101114] p-4"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0">
                <div
                  class="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500"
                >
                  {{ item.cityName }} · {{ item.type === "window" ? "Окно" : "Событие" }}
                </div>
                <div class="mt-1 text-sm font-bold text-white">{{ item.title }}</div>
                <div class="mt-0.5 text-xs text-slate-400">{{ item.subtitle }}</div>
                <div class="mt-1.5 text-[11px] text-slate-500">{{ item.meta }}</div>
              </div>
              <div class="flex shrink-0 flex-col items-end gap-2">
                <div class="font-mono text-xl font-bold text-[#f5c451]">{{ item.estimate }}</div>
                <button
                  type="button"
                  aria-label="Убрать из избранного"
                  class="flex h-9 w-9 items-center justify-center rounded-xl border border-white/5 bg-white/[0.02] text-[#f5c451] transition active:scale-90"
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
          <h1 class="text-[22px] font-bold tracking-tight text-white">Профиль</h1>
          <p class="mt-1 text-xs text-slate-500">Avio · Telegram Mini App</p>
        </header>
        <div class="space-y-3 px-4">
          <section class="rounded-2xl border border-white/10 bg-[#101114] p-4">
            <div class="flex items-center gap-3">
              <img
                v-if="user?.photo_url"
                :src="user.photo_url"
                alt=""
                class="h-12 w-12 rounded-2xl object-cover"
              />
              <div
                v-else
                class="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#f5c451]/15 text-base font-bold text-[#f5c451]"
              >
                {{ (user?.first_name || "A").slice(0, 1) }}
              </div>
              <div class="min-w-0">
                <div class="truncate text-base font-bold text-white">
                  {{
                    [user?.first_name, user?.last_name].filter(Boolean).join(" ") || "Гость"
                  }}
                </div>
                <div class="truncate text-xs text-slate-500">
                  {{ user?.username ? `@${user.username}` : "Открыто вне Telegram" }}
                </div>
              </div>
            </div>
          </section>

          <section class="rounded-2xl border border-white/10 bg-[#101114] p-4">
            <div class="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500">
              Город
            </div>
            <div class="mt-2.5 flex flex-wrap gap-2">
              <button
                v-for="city in cities"
                :key="city.id"
                type="button"
                class="inline-flex h-9 items-center gap-1.5 rounded-full border px-3.5 text-xs font-medium transition"
                :class="
                  city.id === cityId
                    ? 'border-[#f5c451]/40 bg-[#f5c451]/15 text-[#f5c451]'
                    : 'border-white/10 bg-white/[0.03] text-slate-400'
                "
                @click="chooseCityFromProfile(city.id)"
              >
                {{ city.name }}
              </button>
            </div>
            <div class="mt-3 flex items-center justify-between text-xs text-slate-500">
              <span>Часовой пояс</span>
              <span class="font-mono text-slate-400">{{ timezone }}</span>
            </div>
          </section>

          <section class="grid grid-cols-3 gap-2">
            <div class="rounded-2xl border border-white/10 bg-[#101114] p-3 text-center">
              <div class="font-mono text-xl font-bold text-white">{{ windows.length }}</div>
              <div class="mt-0.5 text-[10px] text-slate-500">окон</div>
            </div>
            <div class="rounded-2xl border border-white/10 bg-[#101114] p-3 text-center">
              <div class="font-mono text-xl font-bold text-white">{{ events.length }}</div>
              <div class="mt-0.5 text-[10px] text-slate-500">событий</div>
            </div>
            <div class="rounded-2xl border border-white/10 bg-[#101114] p-3 text-center">
              <div class="font-mono text-xl font-bold text-[#f5c451]">{{ favorites.length }}</div>
              <div class="mt-0.5 text-[10px] text-slate-500">в избранном</div>
            </div>
          </section>

          <section class="overflow-hidden rounded-2xl border border-white/10 bg-[#101114]">
            <a
              href="/"
              class="flex items-center justify-between border-b border-white/5 px-4 py-3.5 text-sm text-slate-200 active:bg-white/5"
            >
              Открыть полное табло
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 text-slate-500"
                aria-hidden="true"
              >
                <path d="m9 18 6-6-6-6" />
              </svg>
            </a>
            <a
              href="/api/docs"
              target="_blank"
              rel="noopener noreferrer"
              class="flex items-center justify-between px-4 py-3.5 text-sm text-slate-200 active:bg-white/5"
            >
              Документация API
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4 text-slate-500"
                aria-hidden="true"
              >
                <path d="m9 18 6-6-6-6" />
              </svg>
            </a>
          </section>
          <p class="px-1 text-center text-[11px] text-slate-600">
            {{ formatFavoriteDate() }} · данные обновляются автоматически
          </p>
        </div>
      </template>
    </div>

    <!-- Выбор города -->
    <div
      v-if="cityPickerOpen"
      class="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm"
      @click.self="cityPickerOpen = false"
    >
      <div
        class="absolute inset-x-0 bottom-0 mx-auto max-w-[430px] rounded-t-3xl border-t border-white/10 bg-[#111317] px-4 pb-[max(18px,env(safe-area-inset-bottom))] pt-3"
      >
        <div class="mx-auto h-1 w-10 rounded-full bg-white/15"></div>
        <div class="mt-3 flex items-center justify-between px-1">
          <h2 class="text-base font-semibold text-white">Выберите город</h2>
          <button
            type="button"
            aria-label="Закрыть"
            class="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 active:bg-white/5"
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
                ? 'border-[#f5c451]/40 bg-[#f5c451]/10'
                : 'border-white/10 bg-white/[0.03]'
            "
            @click="chooseCity(city.id)"
          >
            <div
              class="text-sm font-semibold"
              :class="city.id === cityId ? 'text-[#f5c451]' : 'text-white'"
            >
              {{ city.name }}
            </div>
            <div class="mt-0.5 text-[10px] uppercase tracking-wide text-slate-500">
              {{ cityCode(city) }}
            </div>
          </button>
        </div>
      </div>
    </div>

    <!-- Нижняя навигация -->
    <nav
      class="fixed bottom-0 left-1/2 z-40 w-full max-w-[430px] -translate-x-1/2 border-t border-white/5 bg-[#090a0d]/95 backdrop-blur-xl"
    >
      <div class="grid grid-cols-3 px-3 pb-[max(8px,env(safe-area-inset-bottom))] pt-2">
        <button
          v-for="nav in navItems"
          :key="nav.id"
          type="button"
          class="flex flex-col items-center gap-1 rounded-xl py-1 text-[10px] font-medium transition"
          :class="bottomTab === nav.id ? 'text-[#f5c451]' : 'text-slate-500'"
          @click="bottomTab = nav.id"
        >
          <span
            class="flex h-8 w-10 items-center justify-center rounded-xl transition"
            :class="bottomTab === nav.id ? 'bg-[#f5c451]/15' : ''"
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
.tg-grid-bg {
  background-image:
    linear-gradient(to right, rgba(148, 163, 184, 0.045) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(148, 163, 184, 0.045) 1px, transparent 1px);
  background-size: 42px 42px;
  -webkit-mask-image: radial-gradient(ellipse 100% 80% at 50% 0%, #000 20%, transparent 85%);
  mask-image: radial-gradient(ellipse 100% 80% at 50% 0%, #000 20%, transparent 85%);
}
</style>

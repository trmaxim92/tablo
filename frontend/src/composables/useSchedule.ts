import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { fetchCatalog, fetchSchedule, openScheduleStream } from "../api";
import type {
  BoardState,
  CityInfo,
  CityOption,
  DateChip,
  DateCount,
  Direction,
  Filters,
  KindInfo,
  LocationInfo,
  LocationOption,
  PeriodFilter,
  ScheduleItem,
  ScheduleMeta,
  ScheduleResponse,
  SourceLink,
  SseState,
  StatsSummary,
  StatusFilter,
} from "../types";
import {
  COMPLETED_STATUSES,
  DIRECTION_LABELS,
  capitalize,
  dateFull,
  dateKeyInTz,
  dateShort,
  formatAge,
  formatClock,
  formatTime,
  isValidDateKey,
  normalizeSearch,
  plural,
  relativeDateTitle,
  searchHaystack,
  shiftDateKey,
  todayKey,
  weekdayLong,
} from "../utils/format";

export interface ScheduleConfig {
  appName: string;
  apiDocsUrl: string;
  defaultCityId: string;
  defaultLocationId: string;
  defaultKind: string;
  defaultTimezone: string;
  pollIntervalSeconds: number;
}

export interface SsePresentation {
  label: string;
  textClass: string;
  dotClass: string;
  pulseClass: string;
}

const FETCH_TIMEOUT_MS = 15000;

function isAbortError(value: unknown): boolean {
  return (
    typeof value === "object" &&
    value !== null &&
    "name" in value &&
    (value as { name?: unknown }).name === "AbortError"
  );
}

function describeError(caught: unknown, timedOut: boolean): string {
  if (timedOut) return "Сервер не ответил вовремя. Попробуйте ещё раз.";
  if (caught instanceof TypeError) {
    return "Сервер недоступен. Проверьте соединение и повторите попытку.";
  }
  if (caught instanceof Error) return caught.message;
  return "Неизвестная ошибка";
}

function signatureOf(item: ScheduleItem): string {
  return [
    item.status,
    item.status_label,
    item.actual_at || "",
    item.planned_at,
    item.place || "",
    item.gate || "",
    item.desk || "",
    item.origin || "",
    item.destination || "",
  ].join("|");
}

export function useSchedule(config: ScheduleConfig) {
  const urlParams = new URLSearchParams(window.location.search);
  const initialDirection = urlParams.get("direction");
  const dateParam = urlParams.get("date");
  const explicitDate: string | null = isValidDateKey(dateParam) ? dateParam : null;

  let dateChosen = explicitDate !== null;

  const catalog = ref<CityInfo[]>([]);
  const catalogLoaded = ref(false);
  const cityId = ref(
    (urlParams.get("city") || config.defaultCityId).trim().toLowerCase(),
  );
  const locationId = ref(
    (urlParams.get("location") || config.defaultLocationId || "").trim().toLowerCase(),
  );
  const kind = ref(
    (urlParams.get("kind") || config.defaultKind).trim().toLowerCase(),
  );

  const now = ref(new Date());
  const direction = ref<Direction>(
    initialDirection === "arrival" || initialDirection === "departure"
      ? initialDirection
      : "departure",
  );
  const selectedDate = ref<string>(explicitDate ?? todayKey(config.defaultTimezone));
  const items = ref<ScheduleItem[]>([]);
  const meta = ref<ScheduleMeta | null>(null);
  const error = ref<string | null>(null);
  const loading = ref(true);
  const refreshing = ref(false);
  const filters = reactive<Filters>({ q: "", terminal: "", period: "", status: "" });
  const flashUids = ref<Set<string>>(new Set());
  const sseState = ref<SseState>("connecting");
  const announcement = ref("");
  const dataAgeBaseSeconds = ref<number | null>(null);
  const dataAppliedAt = ref(0);

  let destroyed = false;
  let initializing = false;
  let requestSeq = 0;
  let initController: AbortController | null = null;
  let fetchController: AbortController | null = null;
  let stream: EventSource | null = null;
  let flashTimer: number | null = null;
  let reloadTimer: number | null = null;
  let tickTimer: number | null = null;
  let lastFetchAt = 0;
  let lastAttemptAt = 0;
  let lastSignature = new Map<string, string>();

  // --- каталог городов и аэропортов ------------------------------------

  const cityOptions = computed<CityOption[]>(() =>
    catalog.value.map((city) => ({
      id: city.id,
      name: city.name,
      airportCodes: [
        ...new Set(
          city.kinds.flatMap((entry) =>
            entry.locations.map((location) => location.code),
          ),
        ),
      ],
    })),
  );

  const currentCity = computed<CityInfo | null>(
    () => catalog.value.find((city) => city.id === cityId.value) ?? catalog.value[0] ?? null,
  );

  const timezone = computed(() => currentCity.value?.timezone ?? config.defaultTimezone);

  const currentKindInfo = computed<KindInfo | null>(() => {
    const city = currentCity.value;
    if (!city) return null;
    return city.kinds.find((entry) => entry.kind === kind.value) ?? city.kinds[0] ?? null;
  });

  const isEventKind = computed(() => kind.value === "event");

  const availableKinds = computed(() => {
    const city = currentCity.value;
    if (!city) return [];
    return city.kinds.map((entry) => ({ kind: entry.kind, label: entry.label }));
  });

  const locationOptions = computed<LocationOption[]>(() =>
    (currentKindInfo.value?.locations ?? []).map((location) => ({
      id: location.id,
      name: location.name,
      code: location.code,
    })),
  );

  const currentLocation = computed<LocationInfo | null>(() => {
    const info = currentKindInfo.value;
    if (!info) return null;
    return info.locations.find((entry) => entry.id === locationId.value) ?? info.locations[0] ?? null;
  });

  const currentSources = computed<SourceLink[]>(() =>
    (currentLocation.value?.sources ?? []).map((source) => ({
      id: source.id,
      name: source.name,
      url: source.url,
    })),
  );

  // --- время и заголовки ------------------------------------------------

  const today = computed(() => dateKeyInTz(now.value, timezone.value));
  const clockLabel = computed(() => formatClock(now.value, timezone.value));
  const todayLabel = computed(() => `${dateFull(today.value)}, ${weekdayLong(today.value)}`);

  const selectedDateTitle = computed(() => capitalize(dateFull(selectedDate.value)));

  const boardTitle = computed(() => {
    if (isEventKind.value) {
      return ["Афиша", selectedDateTitle.value].filter(Boolean).join(" · ");
    }
    const parts = [
      DIRECTION_LABELS[direction.value],
      currentLocation.value?.name ?? "",
      selectedDateTitle.value,
    ].filter(Boolean);
    return parts.join(" · ");
  });

  const heroPrefix = computed(() => {
    if (isEventKind.value) return "Афиша";
    return (currentKindInfo.value?.locations.length ?? 0) > 1
      ? "Расписание аэропортов"
      : "Расписание аэропорта";
  });

  const pageTitle = computed(() => {
    const city = currentCity.value;
    const location = currentLocation.value;
    const parts = [
      location ? `${location.name} (${location.code})` : "",
      city?.name ?? "",
    ].filter(Boolean);
    return parts.length > 0
      ? `${parts.join(" · ")} — ${config.appName}`
      : `Онлайн-табло — ${config.appName}`;
  });

  const dateChips = computed<DateChip[]>(() => {
    const counts = new Map<string, number>();
    for (const entry of meta.value?.available_dates ?? []) {
      counts.set(entry.date, Number(entry.count) || 0);
    }
    const currentToday = today.value;
    const keys = new Set<string>();
    if (isEventKind.value) {
      keys.add(currentToday);
      keys.add(selectedDate.value);
      const upcoming = [...counts.keys()]
        .filter((key) => isValidDateKey(key) && key >= currentToday)
        .sort();
      for (const key of upcoming.slice(0, 10)) keys.add(key);
    } else {
      keys.add(shiftDateKey(currentToday, -1));
      keys.add(currentToday);
      keys.add(shiftDateKey(currentToday, 1));
      keys.add(selectedDate.value);
      for (const key of counts.keys()) {
        if (isValidDateKey(key)) keys.add(key);
      }
    }
    return [...keys]
      .filter(isValidDateKey)
      .sort()
      .map((key) => ({
        key,
        title: relativeDateTitle(key, currentToday),
        short: dateShort(key),
        count: counts.get(key) ?? 0,
        active: key === selectedDate.value,
      }));
  });

  const terminalOptions = computed<string[]>(() => meta.value?.terminals ?? []);

  const stats = computed<StatsSummary>(() => {
    const list = items.value;
    return {
      total: list.length,
      delayed: list.filter((item) => item.status === "delayed").length,
      cancelled: list.filter((item) => item.status === "cancelled").length,
      completed: list.filter((item) => COMPLETED_STATUSES.has(item.status)).length,
    };
  });

  const statsPlaceholder = computed(() => meta.value === null);

  const hasActiveFilters = computed(
    () =>
      Boolean(filters.q.trim()) ||
      Boolean(filters.terminal) ||
      Boolean(filters.period) ||
      Boolean(filters.status),
  );

  function filterItems(list: ScheduleItem[]): ScheduleItem[] {
    const query = normalizeSearch(filters.q);
    const terminal = filters.terminal;
    const period = filters.period;
    const statusFilter = filters.status;

    let startHour: number | null = null;
    let endHour: number | null = null;
    if (period) {
      const [start, end] = period.split("-").map(Number);
      startHour = start;
      endHour = end;
    }

    return list.filter((item) => {
      if (terminal && item.place !== terminal) return false;
      if (statusFilter === "delayed" && item.status !== "delayed") return false;
      if (statusFilter === "cancelled" && item.status !== "cancelled") return false;
      if (statusFilter === "completed" && !COMPLETED_STATUSES.has(item.status)) return false;
      if (startHour !== null && endHour !== null) {
        const hour = parseInt(formatTime(item.planned_at, timezone.value).slice(0, 2), 10);
        if (!Number.isFinite(hour) || hour < startHour || hour >= endHour) return false;
      }
      if (query && !searchHaystack(item).includes(query)) return false;
      return true;
    });
  }

  const filteredItems = computed(() => filterItems(items.value));

  const nearestAvailableDate = computed<DateCount | null>(() => {
    const dates = (meta.value?.available_dates ?? []).filter(
      (entry) => Number(entry.count) > 0 && entry.date !== selectedDate.value,
    );
    if (dates.length === 0) return null;
    const target = Date.parse(`${selectedDate.value}T00:00:00Z`);
    let best: DateCount = dates[0];
    let bestDiff = Number.POSITIVE_INFINITY;
    for (const entry of dates) {
      const diff = Math.abs(Date.parse(`${entry.date}T00:00:00Z`) - target);
      if (diff < bestDiff) {
        best = entry;
        bestDiff = diff;
      }
    }
    return best;
  });

  const boardState = computed<BoardState>(() => {
    if (loading.value) return "loading";
    if (error.value && items.value.length === 0) return "error";
    if (items.value.length === 0) return "empty-date";
    if (filteredItems.value.length === 0) return "empty-filters";
    return "ready";
  });

  const boardSubtitle = computed(() => {
    if (loading.value) return "Получаем актуальные данные источника";
    if (error.value && items.value.length === 0) return "Данные временно недоступны";
    if (items.value.length === 0) {
      return isEventKind.value
        ? "Событий на выбранную дату нет"
        : "Рейсов на выбранную дату нет";
    }
    if (hasActiveFilters.value) {
      return `Показано ${filteredItems.value.length} из ${items.value.length}`;
    }
    const total = items.value.length;
    if (isEventKind.value) {
      return `${total} ${plural(total, "событие", "события", "событий")} · обновляется автоматически`;
    }
    return `${total} ${plural(total, "рейс", "рейса", "рейсов")} · обновляется автоматически`;
  });

  const updatedAgeSeconds = computed<number | null>(() => {
    void now.value;
    if (dataAgeBaseSeconds.value === null || !dataAppliedAt.value) return null;
    return dataAgeBaseSeconds.value + Math.max(0, Date.now() - dataAppliedAt.value) / 1000;
  });

  const lastUpdatedLabel = computed(() => {
    if (updatedAgeSeconds.value === null) return "Нет данных";
    return `Обновлено ${formatAge(updatedAgeSeconds.value)}`;
  });

  const staleMessage = computed<string | null>(() => {
    const currentMeta = meta.value;
    if (!currentMeta) return null;
    const hasSourceError = currentMeta.sources.some((source) => Boolean(source.error));
    if (!currentMeta.stale && !hasSourceError) return null;
    const lastSuccess = currentMeta.updated_at
      ? ` Последнее успешное обновление: ${formatTime(currentMeta.updated_at, timezone.value)}.`
      : "";
    return `Источник может быть временно недоступен — показаны последние сохранённые данные.${lastSuccess}`;
  });

  const updateErrorMessage = computed<string | null>(() => {
    if (!error.value || items.value.length === 0) return null;
    return `Не удалось обновить данные: ${error.value}. Показаны последние загруженные результаты.`;
  });

  const ssePresentation = computed<SsePresentation>(() => {
    switch (sseState.value) {
      case "connected":
        return {
          label: "В эфире",
          textClass: "text-emerald-200",
          dotClass: "bg-emerald-400",
          pulseClass: "animate-ping bg-emerald-400 opacity-70",
        };
      case "fallback":
        return {
          label: "Автообновление",
          textClass: "text-amber-200",
          dotClass: "bg-amber-400",
          pulseClass: "hidden",
        };
      case "reconnecting":
        return {
          label: "Переподключение…",
          textClass: "text-amber-200",
          dotClass: "bg-amber-400",
          pulseClass: "hidden",
        };
      default:
        return {
          label: "Подключение…",
          textClass: "text-amber-200",
          dotClass: "bg-amber-400",
          pulseClass: "hidden",
        };
    }
  });

  // --- URL и выбор города/аэропорта -------------------------------------

  function syncUrl(): void {
    const url = new URL(window.location.href);
    url.searchParams.set("city", cityId.value);
    url.searchParams.set("kind", kind.value);
    if (locationId.value) {
      url.searchParams.set("location", locationId.value);
    } else {
      url.searchParams.delete("location");
    }
    if (isEventKind.value) {
      url.searchParams.delete("direction");
    } else {
      url.searchParams.set("direction", direction.value);
    }
    url.searchParams.set("date", selectedDate.value);
    window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }

  function resolveInitialSelection(): void {
    const cities = catalog.value;
    const city =
      cities.find((entry) => entry.id === cityId.value) ??
      cities.find((entry) => entry.id === config.defaultCityId) ??
      cities[0];
    if (!city) throw new Error("Каталог расписаний пуст");
    cityId.value = city.id;

    const info =
      city.kinds.find((entry) => entry.kind === kind.value) ??
      city.kinds.find((entry) => entry.kind === config.defaultKind) ??
      city.kinds[0];
    if (!info) throw new Error("В каталоге нет доступных типов расписания");
    kind.value = info.kind;

    const location =
      info.locations.find((entry) => entry.id === locationId.value) ??
      info.locations.find((entry) => entry.id === config.defaultLocationId) ??
      info.locations[0];
    locationId.value = location?.id ?? "";

    if (!dateChosen) {
      selectedDate.value = todayKey(city.timezone);
    }
  }

  function setSseState(next: SseState): void {
    sseState.value = next;
  }

  function resetBoardData(): void {
    items.value = [];
    meta.value = null;
    error.value = null;
    lastSignature = new Map();
    flashUids.value = new Set();
    dataAgeBaseSeconds.value = null;
    dataAppliedAt.value = 0;
    if (flashTimer !== null) {
      window.clearTimeout(flashTimer);
      flashTimer = null;
    }
  }

  function applyData(data: ScheduleResponse, flash: boolean): void {
    const previous = lastSignature;
    const nextSignature = new Map<string, string>();
    for (const item of data.items) nextSignature.set(item.uid, signatureOf(item));

    let changedCount = 0;
    if (flash && previous.size > 0) {
      const changed = new Set<string>();
      for (const [uid, signature] of nextSignature) {
        if (previous.get(uid) !== signature) {
          changed.add(uid);
          changedCount += 1;
        }
      }
      flashUids.value = changed;
      if (flashTimer !== null) window.clearTimeout(flashTimer);
      flashTimer = window.setTimeout(() => {
        flashUids.value = new Set();
        flashTimer = null;
      }, 2800);
    } else {
      flashUids.value = new Set();
    }

    lastSignature = nextSignature;
    items.value = data.items;
    meta.value = data.meta;
    error.value = null;

    if (filters.terminal && !data.meta.terminals.includes(filters.terminal)) {
      filters.terminal = "";
    }

    const fetchedAt = Date.now();
    lastFetchAt = fetchedAt;
    lastAttemptAt = fetchedAt;

    if (data.meta.updated_at && data.meta.generated_at) {
      const ageMs = Date.parse(data.meta.generated_at) - Date.parse(data.meta.updated_at);
      dataAgeBaseSeconds.value = Number.isFinite(ageMs) ? Math.max(0, ageMs / 1000) : null;
    } else {
      dataAgeBaseSeconds.value = null;
    }
    dataAppliedAt.value = Date.now();

    if (!flash || changedCount > 0) {
      announcement.value = isEventKind.value
        ? `Афиша обновлена. Событий: ${data.items.length}.`
        : `Расписание обновлено. Рейсов: ${data.items.length}.`;
    }
  }

  async function loadSchedule(options: { silent?: boolean } = {}): Promise<void> {
    if (!catalogLoaded.value) return;

    const silent = options.silent ?? false;
    const isSilent = silent && (items.value.length > 0 || Boolean(error.value));

    const seq = ++requestSeq;
    fetchController?.abort();
    const controller = new AbortController();
    fetchController = controller;

    let timedOut = false;
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, FETCH_TIMEOUT_MS);

    if (isSilent) {
      refreshing.value = true;
    } else {
      loading.value = true;
      refreshing.value = false;
      error.value = null;
    }
    lastAttemptAt = Date.now();

    try {
      const data = await fetchSchedule({
        city: cityId.value,
        location: currentLocation.value?.id ?? locationId.value,
        kind: kind.value,
        direction: isEventKind.value ? undefined : direction.value,
        date: selectedDate.value,
        signal: controller.signal,
      });
      if (seq !== requestSeq || destroyed) return;
      applyData(data, isSilent);
    } catch (caught) {
      if (seq !== requestSeq || destroyed) return;
      if (!timedOut && isAbortError(caught)) return;
      error.value = describeError(caught, timedOut);
    } finally {
      window.clearTimeout(timeoutId);
      if (seq === requestSeq) {
        loading.value = false;
        refreshing.value = false;
      }
    }
  }

  async function initialize(): Promise<void> {
    if (initializing) return;
    initializing = true;
    loading.value = true;
    refreshing.value = false;
    error.value = null;

    const controller = new AbortController();
    initController = controller;
    let timedOut = false;
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, FETCH_TIMEOUT_MS);

    try {
      const response = await fetchCatalog(controller.signal);
      if (destroyed) return;
      if (response.cities.length === 0) {
        throw new Error("Каталог расписаний пуст");
      }
      catalog.value = response.cities;
      catalogLoaded.value = true;
      resolveInitialSelection();
      syncUrl();
      connectStream();
      await loadSchedule({ silent: false });
    } catch (caught) {
      if (destroyed || catalogLoaded.value) return;
      if (isAbortError(caught) && !timedOut) return;
      error.value = describeError(caught, timedOut);
    } finally {
      window.clearTimeout(timeoutId);
      if (initController === controller) initController = null;
      initializing = false;
      if (!catalogLoaded.value) {
        loading.value = false;
      }
    }
  }

  function scheduleSilentReload(delay = 250): void {
    if (reloadTimer !== null) window.clearTimeout(reloadTimer);
    reloadTimer = window.setTimeout(() => {
      reloadTimer = null;
      if (loading.value) {
        scheduleSilentReload(350);
        return;
      }
      void loadSchedule({ silent: true });
    }, delay);
  }

  function changeCity(nextCityId: string): void {
    if (nextCityId === cityId.value) return;
    const nextCity = catalog.value.find((entry) => entry.id === nextCityId);
    if (!nextCity) return;

    const wasToday = selectedDate.value === todayKey(timezone.value);
    const nextKind =
      nextCity.kinds.find((entry) => entry.kind === kind.value) ??
      nextCity.kinds.find((entry) => entry.kind === config.defaultKind) ??
      nextCity.kinds[0];
    if (!nextKind) return;

    cityId.value = nextCity.id;
    kind.value = nextKind.kind;
    locationId.value = nextKind.locations[0]?.id ?? "";
    if (wasToday) {
      selectedDate.value = todayKey(nextCity.timezone);
      dateChosen = true;
    }

    filters.q = "";
    filters.terminal = "";
    filters.period = "";
    filters.status = "";
    resetBoardData();
    syncUrl();
    connectStream();
    void loadSchedule({ silent: false });
  }

  function changeLocation(nextLocationId: string): void {
    if (nextLocationId === (currentLocation.value?.id ?? "")) return;
    if (!locationOptions.value.some((option) => option.id === nextLocationId)) return;

    locationId.value = nextLocationId;
    filters.q = "";
    filters.terminal = "";
    filters.period = "";
    filters.status = "";
    resetBoardData();
    syncUrl();
    void loadSchedule({ silent: false });
  }

  function changeKind(nextKind: string): void {
    if (nextKind === kind.value) return;
    const city = currentCity.value;
    if (!city) return;
    const nextInfo = city.kinds.find((entry) => entry.kind === nextKind);
    if (!nextInfo) return;

    kind.value = nextKind;
    const keepLocation = nextInfo.locations.find((entry) => entry.id === locationId.value);
    locationId.value = keepLocation?.id ?? nextInfo.locations[0]?.id ?? "";
    filters.q = "";
    filters.terminal = "";
    filters.period = "";
    filters.status = "";
    resetBoardData();
    syncUrl();
    connectStream();
    void loadSchedule({ silent: false });
  }

  function changeDirection(next: Direction): void {
    if (next === direction.value) return;
    direction.value = next;
    filters.q = "";
    filters.terminal = "";
    filters.period = "";
    filters.status = "";
    resetBoardData();
    syncUrl();
    void loadSchedule({ silent: false });
  }

  function changeDate(next: string): void {
    if (!isValidDateKey(next) || next === selectedDate.value) return;
    dateChosen = true;
    selectedDate.value = next;
    resetBoardData();
    syncUrl();
    void loadSchedule({ silent: false });
  }

  function resetFilters(): void {
    filters.q = "";
    filters.terminal = "";
    filters.period = "" as PeriodFilter;
    filters.status = "" as StatusFilter;
  }

  function refreshNow(): void {
    if (loading.value || refreshing.value) return;
    if (!catalogLoaded.value) {
      void initialize();
      return;
    }
    void loadSchedule({ silent: true });
  }

  function retry(): void {
    if (!catalogLoaded.value) {
      void initialize();
      return;
    }
    void loadSchedule({ silent: false });
  }

  function selectNearestDate(): void {
    const nearest = nearestAvailableDate.value;
    if (nearest) changeDate(nearest.date);
  }

  function connectStream(): void {
    if (stream) {
      stream.close();
      stream = null;
    }
    if (!("EventSource" in window)) {
      setSseState("fallback");
      return;
    }

    const streamCity = cityId.value;
    const streamKind = kind.value;
    setSseState("connecting");
    const source = openScheduleStream(streamCity, streamKind);
    stream = source;

    source.onopen = () => {
      if (stream === source) setSseState("connected");
    };

    source.addEventListener("connected", () => {
      if (stream !== source) return;
      setSseState("connected");
      if (!loading.value && Date.now() - lastFetchAt > 3000) {
        scheduleSilentReload(120);
      }
    });

    source.addEventListener("schedule.updated", (event: Event) => {
      if (stream !== source) return;
      setSseState("connected");
      const message = event as MessageEvent<string>;
      try {
        const payload = JSON.parse(message.data) as { city_id?: string; kind?: string };
        if (payload.city_id !== streamCity || payload.kind !== streamKind) return;
      } catch {
        // Некорректное событие игнорируем.
      }
      scheduleSilentReload(250);
    });

    source.onerror = () => {
      if (stream !== source) return;
      if (source.readyState === EventSource.CLOSED) {
        setSseState("fallback");
      } else {
        setSseState("reconnecting");
      }
    };
  }

  function maybeAutoRefresh(): void {
    if (document.visibilityState !== "visible") return;
    if (loading.value || refreshing.value || !lastAttemptAt) return;
    const intervalMs =
      sseState.value === "connected"
        ? Math.max(60000, config.pollIntervalSeconds * 2000)
        : Math.max(10, config.pollIntervalSeconds) * 1000;
    if (Date.now() - lastAttemptAt >= intervalMs) {
      void loadSchedule({ silent: true });
    }
  }

  function handleVisibilityChange(): void {
    if (
      document.visibilityState === "visible" &&
      catalogLoaded.value &&
      lastAttemptAt > 0 &&
      Date.now() - lastAttemptAt > 15000 &&
      !loading.value &&
      !refreshing.value
    ) {
      void loadSchedule({ silent: true });
    }
  }

  onMounted(() => {
    document.addEventListener("visibilitychange", handleVisibilityChange);
    void initialize();
    tickTimer = window.setInterval(() => {
      now.value = new Date();
      maybeAutoRefresh();
    }, 1000);
  });

  onBeforeUnmount(() => {
    destroyed = true;
    requestSeq += 1;
    initController?.abort();
    fetchController?.abort();
    stream?.close();
    stream = null;
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    if (tickTimer !== null) window.clearInterval(tickTimer);
    if (flashTimer !== null) window.clearTimeout(flashTimer);
    if (reloadTimer !== null) window.clearTimeout(reloadTimer);
  });

  return {
    direction,
    selectedDate,
    filters,
    flashUids,
    error,
    loading,
    refreshing,
    announcement,
    todayLabel,
    clockLabel,
    boardTitle,
    boardSubtitle,
    dateChips,
    terminalOptions,
    stats,
    statsPlaceholder,
    filteredItems,
    hasActiveFilters,
    nearestAvailableDate,
    boardState,
    lastUpdatedLabel,
    staleMessage,
    updateErrorMessage,
    ssePresentation,
    cityOptions,
    locationOptions,
    kind,
    cityId,
    currentCity,
    currentLocation,
    currentSources,
    timezone,
    heroPrefix,
    pageTitle,
    isEventKind,
    availableKinds,
    changeKind,
    changeDirection,
    changeDate,
    resetFilters,
    refreshNow,
    retry,
    selectNearestDate,
    changeCity,
    changeLocation,
  };
}

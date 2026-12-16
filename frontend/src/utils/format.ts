import type { Direction, ScheduleItem, StatusCode } from "../types";

export const DIRECTION_LABELS: Record<Direction, string> = {
  arrival: "Прилёт",
  departure: "Вылет",
};

export interface StatusStyle {
  pill: string;
  dot: string;
  timeAccent: string;
  row: string;
}

export const STATUS_STYLES: Record<StatusCode, StatusStyle> = {
  scheduled: {
    pill: "border-sky-400/20 bg-sky-400/10 text-sky-200",
    dot: "bg-sky-400",
    timeAccent: "text-sky-300",
    row: "",
  },
  check_in: {
    pill: "border-cyan-400/20 bg-cyan-400/10 text-cyan-200",
    dot: "bg-cyan-300",
    timeAccent: "text-cyan-300",
    row: "",
  },
  check_in_closed: {
    pill: "border-indigo-400/20 bg-indigo-400/10 text-indigo-200",
    dot: "bg-indigo-300",
    timeAccent: "text-indigo-300",
    row: "",
  },
  delayed: {
    pill: "border-amber-400/25 bg-amber-400/10 text-amber-200",
    dot: "bg-amber-300",
    timeAccent: "text-amber-300",
    row: "bg-amber-400/[0.035]",
  },
  departed: {
    pill: "border-emerald-400/20 bg-emerald-400/10 text-emerald-200",
    dot: "bg-emerald-300",
    timeAccent: "text-emerald-300",
    row: "",
  },
  landed: {
    pill: "border-emerald-400/20 bg-emerald-400/10 text-emerald-200",
    dot: "bg-emerald-300",
    timeAccent: "text-emerald-300",
    row: "",
  },
  cancelled: {
    pill: "border-rose-400/25 bg-rose-400/10 text-rose-200",
    dot: "bg-rose-300",
    timeAccent: "text-rose-300",
    row: "bg-rose-400/[0.035]",
  },
  unknown: {
    pill: "border-slate-400/20 bg-slate-400/10 text-slate-300",
    dot: "bg-slate-400",
    timeAccent: "text-slate-200",
    row: "",
  },
};

export const STATUS_FALLBACK_LABELS: Record<StatusCode, string> = {
  scheduled: "По расписанию",
  check_in: "Регистрация",
  check_in_closed: "Регистрация закрыта",
  delayed: "Задерживается",
  departed: "Вылетел",
  landed: "Прибыл",
  cancelled: "Отменён",
  unknown: "Статус уточняется",
};

export const COMPLETED_STATUSES: ReadonlySet<StatusCode> = new Set<StatusCode>([
  "landed",
  "departed",
]);

export function statusStyle(code: StatusCode): StatusStyle {
  return STATUS_STYLES[code] ?? STATUS_STYLES.unknown;
}

export function statusLabel(item: Pick<ScheduleItem, "status" | "status_label">): string {
  return item.status_label || STATUS_FALLBACK_LABELS[item.status] || "Статус уточняется";
}

const formatterCache = new Map<string, Intl.DateTimeFormat>();

function getFormatter(
  locale: string,
  timeZone: string,
  options: Intl.DateTimeFormatOptions,
): Intl.DateTimeFormat {
  const key = `${locale}|${timeZone}|${JSON.stringify(options)}`;
  let value = formatterCache.get(key);
  if (!value) {
    value = new Intl.DateTimeFormat(locale, { timeZone, ...options });
    formatterCache.set(key, value);
  }
  return value;
}

const DATE_KEY_RE = /^\d{4}-\d{2}-\d{2}$/;

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

export function dateKeyInTz(value: Date | string, timezone: string): string {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = getFormatter("en-US", timezone, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  const map: Record<string, string> = {};
  for (const part of parts) {
    if (part.type !== "literal") map[part.type] = part.value;
  }
  return `${map.year}-${map.month}-${map.day}`;
}

export function isValidDateKey(value: string | null | undefined): value is string {
  if (!value || !DATE_KEY_RE.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

export function todayKey(timezone: string): string {
  return dateKeyInTz(new Date(), timezone);
}

export function shiftDateKey(key: string, days: number): string {
  const [year, month, day] = key.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return `${date.getUTCFullYear()}-${pad2(date.getUTCMonth() + 1)}-${pad2(date.getUTCDate())}`;
}

function utcDateForKey(key: string): Date {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day, 12));
}

export function dateShort(key: string): string {
  return getFormatter("ru-RU", "UTC", { day: "numeric", month: "short" })
    .format(utcDateForKey(key))
    .replace(".", "");
}

export function dateFull(key: string): string {
  return getFormatter("ru-RU", "UTC", { day: "numeric", month: "long" }).format(
    utcDateForKey(key),
  );
}

export function weekdayLong(key: string): string {
  return getFormatter("ru-RU", "UTC", { weekday: "long" })
    .format(utcDateForKey(key))
    .replace(".", "");
}

export function weekdayShort(key: string): string {
  return getFormatter("ru-RU", "UTC", { weekday: "short" })
    .format(utcDateForKey(key))
    .replace(".", "");
}

export function capitalize(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
}

export function formatTime(iso: string | null | undefined, timezone: string): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return getFormatter("ru-RU", timezone, {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(date);
}

export function formatClock(date: Date, timezone: string): string {
  return getFormatter("ru-RU", timezone, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).format(date);
}

export function relativeDateTitle(key: string, today: string): string {
  if (key === today) return "Сегодня";
  if (key === shiftDateKey(today, 1)) return "Завтра";
  if (key === shiftDateKey(today, -1)) return "Вчера";
  return capitalize(weekdayShort(key));
}

export function plural(count: number, one: string, few: string, many: string): string {
  const mod10 = Math.abs(count) % 10;
  const mod100 = Math.abs(count) % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

export function formatAge(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  if (total < 10) return "только что";
  if (total < 60) return `${total} сек назад`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes} ${plural(minutes, "минуту", "минуты", "минут")} назад`;
  const hours = Math.floor(minutes / 60);
  return `${hours} ${plural(hours, "час", "часа", "часов")} назад`;
}

export function normalizeSearch(value: string): string {
  return value.trim().toLowerCase().replace(/ё/g, "е");
}

export function searchHaystack(item: ScheduleItem): string {
  const details = item.details || {};
  const venueAddress =
    typeof details.venue_address === "string" ? details.venue_address : null;
  const eventFormat =
    typeof details.event_format === "string" ? details.event_format : null;
  const description =
    typeof details.description === "string" ? details.description : null;
  const parts: Array<string | null | undefined> = [
    item.code,
    item.title,
    item.origin,
    item.destination,
    item.place,
    item.status_label,
    details.flight_number_original,
    details.airline_en,
    details.airport_en,
    venueAddress,
    eventFormat,
    description,
  ];
  for (const key of ["codeshare_flights", "codeshare_airlines", "genres"] as const) {
    const value = details[key];
    if (Array.isArray(value)) parts.push(...value.map(String));
  }
  return normalizeSearch(parts.filter(Boolean).join(" "));
}

export function getRemoteCity(item: ScheduleItem): string {
  if (item.direction === "arrival") return item.origin || "—";
  if (item.direction === "departure") return item.destination || "—";
  return item.destination || item.origin || "—";
}

export function gatewayLabel(item: ScheduleItem): string {
  return item.direction === "arrival" ? "Откуда" : "Куда";
}

export function flightTypeLabel(item: ScheduleItem): string {
  const value = item.details?.flight_type;
  return typeof value === "string" ? value : "";
}

export function codeshareText(item: ScheduleItem): string {
  const flights = item.details?.codeshare_flights;
  if (!Array.isArray(flights) || flights.length === 0) return "";
  const normalized = flights.filter(Boolean).map(String);
  if (normalized.length === 0) return "";
  const shown = normalized.slice(0, 2).join(", ");
  const more = normalized.length > 2 ? ` +${normalized.length - 2}` : "";
  return `Совместно: ${shown}${more}`;
}

export interface TimeView {
  plan: string;
  actual: string | null;
  secondary: string;
  accentClass: string;
}

export function buildTimeView(item: ScheduleItem, timezone: string): TimeView {
  const plan = formatTime(item.planned_at, timezone);
  const planDate = item.planned_date || dateKeyInTz(item.planned_at, timezone);
  const style = statusStyle(item.status);

  if (item.actual_at) {
    const actualDate = new Date(item.actual_at);
    const planDateObj = new Date(item.planned_at);
    if (
      !Number.isNaN(actualDate.getTime()) &&
      !Number.isNaN(planDateObj.getTime()) &&
      actualDate.getTime() !== planDateObj.getTime()
    ) {
      const actualKey = dateKeyInTz(actualDate, timezone);
      const prefix = actualKey !== planDate ? `${dateShort(planDate)} ` : "";
      return {
        plan,
        actual: formatTime(item.actual_at, timezone),
        secondary: `план ${prefix}${plan}`,
        accentClass: style.timeAccent,
      };
    }
  }

  return {
    plan,
    actual: null,
    secondary: dateShort(planDate),
    accentClass: "text-slate-100",
  };
}

export function formatEventStart(item: ScheduleItem, timezone: string): string {
  const precision = item.details?.start_precision;
  if (precision === "date") return "Весь день";
  return formatTime(item.planned_at, timezone);
}

export function formatEventEnd(item: ScheduleItem, timezone: string): string {
  const details = item.details || {};
  const endsAt = typeof details.ends_at === "string" ? details.ends_at : "";
  const precision = typeof details.end_precision === "string" ? details.end_precision : "";
  if (!endsAt || precision === "unknown") return "";
  const endKey = dateKeyInTz(endsAt, timezone);
  const planKey = item.planned_date || dateKeyInTz(item.planned_at, timezone);
  if (precision === "date_only") {
    if (endKey === planKey) return "до конца дня";
    return `до ${dateShort(endKey)}`;
  }
  const prefix = precision === "estimated" ? "≈ до " : "до ";
  const time = formatTime(endsAt, timezone);
  if (endKey !== planKey) return `${prefix}${dateShort(endKey)}, ${time}`;
  return `${prefix}${time}`;
}

export function eventMetaLine(item: ScheduleItem): string {
  const details = item.details || {};
  const parts: string[] = [];
  const price = details.price_min;
  if (typeof price === "number") {
    parts.push(price <= 0 ? "Бесплатно" : `от ${price.toLocaleString("ru-RU")} ₽`);
  }
  const rating = details.rating;
  if (typeof rating === "number") {
    const reviews = details.reviews_count;
    const suffix =
      typeof reviews === "number" && reviews > 0 ? ` (${reviews})` : "";
    parts.push(`★ ${rating.toFixed(1)}${suffix}`);
  }
  const genres = details.genres;
  if (Array.isArray(genres)) {
    for (const genre of genres.slice(0, 2)) {
      if (typeof genre === "string" && genre.trim()) parts.push(genre);
    }
  }
  return parts.join(" · ");
}

export function attendanceScopeLabel(scope: string | null | undefined): string {
  switch (scope) {
    case "per_session":
      return "за сеанс";
    case "per_day":
      return "в день";
    case "per_event":
      return "на событие";
    default:
      return "оценка";
  }
}

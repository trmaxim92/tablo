import type { ScheduleConfig } from "./composables/useSchedule";

const env = import.meta.env;

export const appConfig: ScheduleConfig = {
  appName: env.VITE_APP_NAME || "Avio",
  apiDocsUrl: env.VITE_API_DOCS_URL || "/api/docs",
  defaultCityId: env.VITE_CITY_ID || "kazan",
  defaultLocationId: env.VITE_LOCATION_ID || "",
  defaultKind: env.VITE_TRANSPORT_KIND || "plane",
  defaultTimezone: env.VITE_TIMEZONE || "Europe/Moscow",
  pollIntervalSeconds: Math.max(5, Number(env.VITE_POLL_INTERVAL_SECONDS) || 30),
};

<script setup lang="ts">
import { computed } from "vue";
import FlightTime from "./FlightTime.vue";
import StatusPill from "./StatusPill.vue";
import type { AttendanceEstimate, BoardState, DateCount, ScheduleItem } from "../types";
import {
  attendanceScopeLabel,
  codeshareText,
  dateShort,
  eventMetaLine,
  flightTypeLabel,
  formatEventEnd,
  formatEventStart,
  gatewayLabel,
  getRemoteCity,
  statusStyle,
} from "../utils/format";

const props = defineProps<{
  state: BoardState;
  items: ScheduleItem[];
  kind?: string;
  errorMessage: string | null;
  timezone: string;
  flashUids: Set<string>;
  nearestDate: DateCount | null;
}>();

const emit = defineEmits<{
  retry: [];
  resetFilters: [];
  nearestDate: [];
}>();

const isEvent = computed(() => props.kind === "event");

function eventStartText(item: ScheduleItem): string {
  return formatEventStart(item, props.timezone);
}

function eventEndText(item: ScheduleItem): string {
  return formatEventEnd(item, props.timezone);
}

function eventMeta(item: ScheduleItem): string {
  return eventMetaLine(item);
}

function venueAddress(item: ScheduleItem): string {
  const value = item.details?.venue_address;
  return typeof value === "string" ? value : "";
}

function attendanceEstimate(item: ScheduleItem): AttendanceEstimate | null {
  const value = item.details?.attendance_estimate;
  if (!value || typeof value !== "object") return null;
  return value;
}

function attendanceRange(item: ScheduleItem): string {
  const estimate = attendanceEstimate(item);
  if (!estimate) return "—";
  return `≈ ${estimate.min.toLocaleString("ru-RU")}–${estimate.max.toLocaleString("ru-RU")} чел.`;
}

function attendanceMeta(item: ScheduleItem): string {
  const estimate = attendanceEstimate(item);
  if (!estimate) return "нет данных";
  return `${attendanceScopeLabel(estimate.scope)} · оценка`;
}

const skeletonBars = [
  "bg-white/[0.045]",
  "bg-white/[0.04]",
  "bg-white/[0.035]",
  "bg-white/[0.03]",
  "bg-white/[0.025]",
];
</script>

<template>
  <div v-if="state === 'loading'" class="p-5 sm:p-6" role="status">
    <div class="flex items-center gap-3 text-sm text-slate-400">
      <span
        class="h-4 w-4 animate-spin rounded-full border-2 border-sky-400/25 border-t-sky-400"
        aria-hidden="true"
      ></span>
      Загружаем расписание…
    </div>
    <div class="mt-6 space-y-4">
      <div
        v-for="bar in skeletonBars"
        :key="bar"
        class="h-11 animate-pulse rounded-xl"
        :class="bar"
      ></div>
    </div>
  </div>

  <div
    v-else-if="state === 'error'"
    class="flex flex-col items-center justify-center px-6 py-16 text-center"
  >
    <div
      class="flex h-14 w-14 items-center justify-center rounded-2xl border border-rose-400/20 bg-rose-400/10 text-rose-300"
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
        <path d="M12 9v4M12 17h.01" />
        <path
          d="M10.3 3.9 2.4 17.2A2 2 0 0 0 4.1 20h15.8a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0Z"
        />
      </svg>
    </div>
    <h3 class="mt-4 text-base font-semibold text-white">Не удалось загрузить расписание</h3>
    <p class="mt-1 max-w-md text-sm leading-relaxed text-slate-400">
      {{ errorMessage || "Проверьте соединение и попробуйте ещё раз." }}
    </p>
    <button
      type="button"
      class="mt-5 inline-flex h-10 items-center gap-2 rounded-xl bg-sky-400 px-4 text-sm font-semibold text-slate-950 transition hover:bg-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/70"
      @click="emit('retry')"
    >
      Повторить
    </button>
  </div>

  <div
    v-else-if="state === 'empty-date'"
    class="flex flex-col items-center justify-center px-6 py-16 text-center"
  >
    <div
      class="flex h-14 w-14 items-center justify-center rounded-2xl border border-white/10 bg-white/5 text-slate-400"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-6 w-6"
        aria-hidden="true"
      >
        <rect x="3" y="5" width="18" height="16" rx="3" />
        <path d="M8 3v4M16 3v4M3 10h18" />
      </svg>
    </div>
    <h3 class="mt-4 text-base font-semibold text-white">
      {{ isEvent ? "На эту дату событий нет" : "На эту дату рейсов нет" }}
    </h3>
    <p class="mt-1 max-w-md text-sm leading-relaxed text-slate-400">
      <template v-if="isEvent">
        В афише пока нет событий за выбранный день. Выберите другую дату или ближайшую
        доступную.
      </template>
      <template v-else>
        В расписании пока нет данных за выбранный день. Выберите другую дату или ближайшую
        доступную.
      </template>
    </p>
    <button
      v-if="nearestDate"
      type="button"
      class="mt-5 inline-flex h-10 items-center gap-2 rounded-xl bg-sky-400 px-4 text-sm font-semibold text-slate-950 transition hover:bg-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/70"
      @click="emit('nearestDate')"
    >
      Ближайшая дата · {{ dateShort(nearestDate.date) }}
    </button>
  </div>

  <div
    v-else-if="state === 'empty-filters'"
    class="flex flex-col items-center justify-center px-6 py-16 text-center"
  >
    <div
      class="flex h-14 w-14 items-center justify-center rounded-2xl border border-white/10 bg-white/5 text-slate-400"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-6 w-6"
        aria-hidden="true"
      >
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.2-3.2" />
      </svg>
    </div>
    <h3 class="mt-4 text-base font-semibold text-white">Ничего не найдено</h3>
    <p class="mt-1 max-w-md text-sm leading-relaxed text-slate-400">
      <template v-if="isEvent">
        Попробуйте изменить запрос или период времени.
      </template>
      <template v-else>
        Попробуйте изменить запрос, терминал, период времени или статус рейса.
      </template>
    </p>
    <button
      type="button"
      class="mt-5 inline-flex h-10 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-semibold text-slate-100 transition hover:border-sky-400/40 hover:bg-sky-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
      @click="emit('resetFilters')"
    >
      Сбросить фильтры
    </button>
  </div>

  <template v-else>
    <div v-if="isEvent" class="hidden md:block">
      <table class="w-full border-collapse text-left">
        <caption class="sr-only">
          Афиша мероприятий
        </caption>
        <thead>
          <tr class="border-b border-white/5 text-[10px] uppercase tracking-[0.16em] text-slate-500">
            <th scope="col" class="px-6 py-3.5 font-medium">Когда</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Событие</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Площадка</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Посещаемость</th>
            <th scope="col" class="px-6 py-3.5 font-medium">Статус</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-white/[0.06]">
          <tr
            v-for="item in items"
            :key="item.uid"
            class="transition-colors hover:bg-white/[0.035]"
            :class="[statusStyle(item.status).row, flashUids.has(item.uid) ? 'row-flash' : '']"
          >
            <td class="whitespace-nowrap px-6 py-4 align-top">
              <div class="font-mono text-lg font-semibold tabular-nums text-white">
                {{ eventStartText(item) }}
              </div>
              <div v-if="eventEndText(item)" class="mt-0.5 text-xs text-slate-400">
                {{ eventEndText(item) }}
              </div>
            </td>
            <td class="px-4 py-4 align-top">
              <div class="text-[15px] font-semibold leading-snug text-white">
                {{ item.title }}
              </div>
              <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400">
                <span
                  class="rounded-md border border-sky-400/20 bg-sky-400/10 px-1.5 py-0.5 text-[11px] font-medium text-sky-200"
                >
                  {{ item.code }}
                </span>
                <span v-if="eventMeta(item)">{{ eventMeta(item) }}</span>
              </div>
            </td>
            <td class="px-4 py-4 align-top">
              <div class="text-sm font-medium text-slate-100">
                {{ item.place || "Площадка не указана" }}
              </div>
              <div
                v-if="venueAddress(item)"
                class="mt-0.5 max-w-[18rem] text-xs leading-relaxed text-slate-500"
              >
                {{ venueAddress(item) }}
              </div>
            </td>
            <td class="px-4 py-4 align-top">
              <div class="font-mono text-sm font-semibold text-emerald-200">
                {{ attendanceRange(item) }}
              </div>
              <div class="mt-0.5 text-[11px] text-slate-500">{{ attendanceMeta(item) }}</div>
            </td>
            <td class="px-6 py-4 align-top">
              <StatusPill :item="item" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="!isEvent" class="hidden md:block">
      <table class="w-full border-collapse text-left">
        <caption class="sr-only">
          Расписание рейсов
        </caption>
        <thead>
          <tr class="border-b border-white/5 text-[10px] uppercase tracking-[0.16em] text-slate-500">
            <th scope="col" class="px-6 py-3.5 font-medium">Время</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Рейс</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Направление</th>
            <th scope="col" class="px-4 py-3.5 font-medium">Терминал / зона</th>
            <th scope="col" class="px-6 py-3.5 font-medium">Статус</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-white/[0.06]">
          <tr
            v-for="item in items"
            :key="item.uid"
            class="transition-colors hover:bg-white/[0.035]"
            :class="[statusStyle(item.status).row, flashUids.has(item.uid) ? 'row-flash' : '']"
          >
            <td class="whitespace-nowrap px-6 py-4 align-top">
              <FlightTime :item="item" :timezone="timezone" />
            </td>
            <td class="px-4 py-4 align-top">
              <div class="font-mono text-[15px] font-semibold tracking-tight text-white">
                {{ item.code }}
              </div>
              <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm text-slate-400">
                <span>{{ item.title }}</span>
                <template v-if="flightTypeLabel(item)">
                  <span class="text-slate-600">·</span>
                  <span class="text-xs text-slate-500">{{ flightTypeLabel(item) }}</span>
                </template>
              </div>
              <div v-if="codeshareText(item)" class="mt-1 text-[11px] text-slate-500">
                {{ codeshareText(item) }}
              </div>
            </td>
            <td class="px-4 py-4 align-top">
              <div class="flex items-center gap-2 text-[15px] font-medium text-slate-100">
                <span
                  class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-sky-400/15 bg-sky-400/10 text-sky-300"
                >
                  <svg
                    v-if="item.direction === 'arrival'"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    class="h-3.5 w-3.5"
                    aria-hidden="true"
                  >
                    <path d="M17 7 7 17M17 17H7V7" />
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
                    <path d="M7 17 17 7M7 7h10v10" />
                  </svg>
                </span>
                <span>{{ getRemoteCity(item) }}</span>
              </div>
              <div class="mt-1 pl-9 text-xs text-slate-500">{{ gatewayLabel(item) }}</div>
            </td>
            <td class="px-4 py-4 align-top">
              <div class="flex flex-col items-start">
                <span
                  class="inline-flex h-8 min-w-8 items-center justify-center rounded-lg border border-white/10 bg-white/5 px-2 font-mono text-sm font-semibold text-slate-100"
                >
                  {{ item.place || "—" }}
                </span>
                <div v-if="item.desk || item.gate" class="mt-1.5 space-y-0.5">
                  <div v-if="item.desk" class="text-xs text-slate-500">
                    Стойки: <span class="text-slate-300">{{ item.desk }}</span>
                  </div>
                  <div v-if="item.gate" class="text-xs text-slate-500">
                    Выход: <span class="text-slate-300">{{ item.gate }}</span>
                  </div>
                </div>
              </div>
            </td>
            <td class="px-6 py-4 align-top">
              <StatusPill :item="item" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="isEvent" class="divide-y divide-white/[0.06] md:hidden">
      <article
        v-for="item in items"
        :key="item.uid"
        class="p-4 transition-colors sm:p-5"
        :class="[statusStyle(item.status).row, flashUids.has(item.uid) ? 'row-flash' : '']"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <div class="font-mono text-base font-semibold tabular-nums text-white">
              {{ eventStartText(item) }}
            </div>
            <div v-if="eventEndText(item)" class="mt-0.5 text-xs text-slate-400">
              {{ eventEndText(item) }}
            </div>
          </div>
          <div class="shrink-0 pt-0.5">
            <StatusPill :item="item" />
          </div>
        </div>
        <div class="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1">
          <span
            class="rounded-md border border-sky-400/20 bg-sky-400/10 px-1.5 py-0.5 text-[11px] font-medium text-sky-200"
          >
            {{ item.code }}
          </span>
          <span class="text-sm font-medium text-white">{{ item.title }}</span>
        </div>
        <div v-if="eventMeta(item)" class="mt-1 text-xs text-slate-400">
          {{ eventMeta(item) }}
        </div>
        <div class="mt-3.5 grid grid-cols-2 gap-3">
          <div class="min-w-0">
            <div class="text-[11px] font-medium uppercase tracking-wider text-slate-500">
              Площадка
            </div>
            <div class="mt-1 text-sm font-medium text-slate-100">
              {{ item.place || "—" }}
            </div>
            <div
              v-if="venueAddress(item)"
              class="mt-0.5 text-xs leading-relaxed text-slate-500"
            >
              {{ venueAddress(item) }}
            </div>
          </div>
          <div>
            <div class="text-[11px] font-medium uppercase tracking-wider text-slate-500">
              Посещаемость
            </div>
            <div class="mt-1 font-mono text-sm font-semibold text-emerald-200">
              {{ attendanceRange(item) }}
            </div>
            <div class="mt-0.5 text-[11px] text-slate-500">{{ attendanceMeta(item) }}</div>
          </div>
        </div>
      </article>
    </div>

    <div v-if="!isEvent" class="divide-y divide-white/[0.06] md:hidden">
      <article
        v-for="item in items"
        :key="item.uid"
        class="p-4 transition-colors sm:p-5"
        :class="[statusStyle(item.status).row, flashUids.has(item.uid) ? 'row-flash' : '']"
      >
        <div class="flex items-start justify-between gap-3">
          <FlightTime :item="item" :timezone="timezone" size-class="text-base" class="min-w-0" />
          <div class="shrink-0 pt-0.5">
            <StatusPill :item="item" />
          </div>
        </div>
        <div class="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1">
          <span class="font-mono text-sm font-semibold tracking-tight text-white">
            {{ item.code }}
          </span>
          <span class="text-sm text-slate-400">{{ item.title }}</span>
        </div>
        <div v-if="codeshareText(item)" class="mt-1 text-[11px] text-slate-500">
          {{ codeshareText(item) }}
        </div>
        <div class="mt-3.5 grid grid-cols-2 gap-3">
          <div class="min-w-0">
            <div class="text-[11px] font-medium uppercase tracking-wider text-slate-500">
              {{ gatewayLabel(item) }}
            </div>
            <div class="mt-1 truncate text-sm font-medium text-slate-100">
              {{ getRemoteCity(item) }}
            </div>
          </div>
          <div>
            <div class="text-[11px] font-medium uppercase tracking-wider text-slate-500">
              Терминал / зона
            </div>
            <div class="mt-1 flex flex-col items-start">
              <span
                class="inline-flex h-8 min-w-8 items-center justify-center rounded-lg border border-white/10 bg-white/5 px-2 font-mono text-sm font-semibold text-slate-100"
              >
                {{ item.place || "—" }}
              </span>
              <div v-if="item.desk || item.gate" class="mt-1.5 space-y-0.5">
                <div v-if="item.desk" class="text-xs text-slate-500">
                  Стойки: <span class="text-slate-300">{{ item.desk }}</span>
                </div>
                <div v-if="item.gate" class="text-xs text-slate-500">
                  Выход: <span class="text-slate-300">{{ item.gate }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </article>
    </div>
  </template>
</template>

<script setup lang="ts">
import { watchEffect } from "vue";
import CitySelect from "./components/CitySelect.vue";
import DateStrip from "./components/DateStrip.vue";
import DirectionTabs from "./components/DirectionTabs.vue";
import FilterBar from "./components/FilterBar.vue";
import LocationTabs from "./components/LocationTabs.vue";
import ScheduleBoard from "./components/ScheduleBoard.vue";
import StatsGrid from "./components/StatsGrid.vue";
import { useSchedule } from "./composables/useSchedule";
import { appConfig } from "./config";

const {
  direction,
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
} = useSchedule(appConfig);

watchEffect(() => {
  document.title = pageTitle.value;
});
</script>

<template>
  <div aria-hidden="true" class="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
    <div
      class="absolute -top-48 left-1/2 h-[44rem] w-[72rem] -translate-x-1/2 rounded-full bg-sky-500/15 blur-[120px]"
    ></div>
    <div
      class="absolute right-[-16rem] top-1/3 h-[34rem] w-[34rem] rounded-full bg-indigo-500/10 blur-[110px]"
    ></div>
    <div
      class="absolute bottom-[-14rem] left-[-10rem] h-[32rem] w-[32rem] rounded-full bg-cyan-400/10 blur-[100px]"
    ></div>
    <div class="bg-grid absolute inset-0"></div>
  </div>

  <div class="mx-auto flex min-h-screen w-full max-w-7xl flex-col px-4 pb-10 sm:px-6 lg:px-8">
    <header class="flex items-center justify-between gap-3 py-6">
      <a
        href="/"
        class="group inline-flex shrink-0 items-center gap-3 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
      >
        <span
          class="flex h-11 w-11 items-center justify-center rounded-2xl bg-gradient-to-br from-sky-400 to-cyan-300 text-slate-950 shadow-lg shadow-sky-500/25"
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
            <path
              d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"
            />
          </svg>
        </span>
        <span class="flex flex-col leading-none">
          <span class="text-xl font-bold tracking-tight text-white">{{ appConfig.appName }}</span>
          <span class="mt-1 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
            онлайн-табло
          </span>
        </span>
      </a>

      <div class="flex min-w-0 items-center gap-2 sm:gap-3">
        <CitySelect
          v-if="cityOptions.length"
          :cities="cityOptions"
          :model-value="cityId"
          @update:model-value="changeCity"
        />
        <div
          v-else
          class="h-10 w-28 animate-pulse rounded-full border border-white/10 bg-white/[0.04]"
        ></div>
        <a
          :href="appConfig.apiDocsUrl"
          target="_blank"
          rel="noopener noreferrer"
          title="Документация приватного API"
          class="hidden h-10 items-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 text-sm font-medium text-slate-300 transition hover:border-sky-400/40 hover:bg-sky-400/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 sm:inline-flex"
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
            <path d="m8 6-6 6 6 6M16 6l6 6-6 6M14 4l-4 16" />
          </svg>
          <span>API</span>
        </a>
      </div>
    </header>

    <main class="flex-1">
      <section class="pt-4 sm:pt-8">
        <div class="flex flex-col gap-7 lg:flex-row lg:items-end lg:justify-between">
          <div class="max-w-2xl">
            <div
              class="inline-flex flex-wrap items-center gap-x-2 gap-y-1 rounded-full border border-white/10 bg-white/[0.04] px-3.5 py-2 text-xs text-slate-400"
            >
              <span class="relative flex h-2 w-2" aria-hidden="true">
                <span
                  class="absolute inline-flex h-full w-full rounded-full"
                  :class="ssePresentation.pulseClass"
                ></span>
                <span
                  class="relative inline-flex h-2 w-2 rounded-full"
                  :class="ssePresentation.dotClass"
                ></span>
              </span>
              <span class="font-medium" :class="ssePresentation.textClass">
                {{ ssePresentation.label }}
              </span>
              <span class="text-slate-600">·</span>
              <span>{{ lastUpdatedLabel }}</span>
            </div>
            <h1 class="mt-4 text-3xl font-semibold tracking-tight text-white sm:text-5xl">
              {{ heroPrefix }}
              <span
                class="bg-gradient-to-r from-sky-300 via-cyan-200 to-emerald-200 bg-clip-text text-transparent"
              >
                {{ currentCity?.name || "…" }}
              </span>
            </h1>
            <p class="mt-3 max-w-xl text-sm leading-relaxed text-slate-400 sm:text-base">
              <template v-if="isEventKind">
                Афиша мероприятий города: даты, время окончания и оценка посещаемости. Выберите
                город — данные обновляются автоматически.
              </template>
              <template v-else>
                Прилёты и вылеты в реальном времени. Выберите город и аэропорт — табло обновляется
                автоматически, без перезагрузки страницы.
              </template>
            </p>
          </div>

          <div class="glass-panel flex items-center gap-3.5 self-start px-5 py-4 lg:self-auto">
            <span
              class="flex h-11 w-11 items-center justify-center rounded-2xl border border-sky-400/15 bg-sky-400/10 text-sky-300"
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
                <circle cx="12" cy="12" r="9" />
                <path d="M12 7v5l3 2" />
              </svg>
            </span>
            <div>
              <div class="text-[10px] font-medium uppercase tracking-[0.18em] text-slate-500">
                Местное время
              </div>
              <div class="font-mono text-2xl font-semibold leading-tight tabular-nums text-white">
                {{ clockLabel }}
              </div>
              <div class="text-xs text-slate-400">{{ todayLabel }}</div>
            </div>
          </div>
        </div>

        <div class="mt-7 flex flex-wrap items-center gap-2" aria-label="Разделы расписания">
          <button
            v-for="entry in availableKinds"
            :key="entry.kind"
            type="button"
            :aria-pressed="entry.kind === kind"
            class="inline-flex h-9 items-center gap-2 rounded-full border px-3.5 text-xs transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
            :class="
              entry.kind === kind
                ? 'border-sky-400/30 bg-sky-400/10 font-semibold text-sky-200'
                : 'border-white/10 bg-white/[0.03] font-medium text-slate-400 hover:border-sky-400/30 hover:text-sky-200'
            "
            @click="changeKind(entry.kind)"
          >
            <svg
              v-if="entry.kind === 'plane'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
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
              v-else-if="entry.kind === 'event'"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5"
              aria-hidden="true"
            >
              <rect x="3" y="5" width="18" height="16" rx="3" />
              <path d="M8 3v4M16 3v4M3 10h18" />
            </svg>
            {{ entry.label }}
          </button>
          <span
            v-if="!availableKinds.some((entry) => entry.kind === 'train')"
            class="inline-flex h-9 items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3.5 text-xs font-medium text-slate-500"
            title="Раздел появится позже"
          >
            Поезда
            <span
              class="rounded-full border border-white/10 px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-slate-500"
            >
              скоро
            </span>
          </span>
        </div>

        <div
          v-if="!isEventKind"
          class="mt-6 flex flex-col gap-2.5 sm:flex-row sm:items-center"
        >
          <span class="text-[10px] font-semibold uppercase tracking-[0.18em] text-slate-500">
            Аэропорт
          </span>
          <LocationTabs
            v-if="locationOptions.length"
            :locations="locationOptions"
            :model-value="currentLocation?.id ?? ''"
            @update:model-value="changeLocation"
          />
          <div
            v-else
            class="h-12 w-56 animate-pulse rounded-2xl border border-white/10 bg-white/[0.04]"
          ></div>
        </div>

        <StatsGrid
          v-if="!isEventKind"
          :stats="stats"
          :direction="direction"
          :placeholder="statsPlaceholder"
        />
      </section>

      <section class="mt-8" aria-label="Онлайн-табло">
        <div class="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
          <DirectionTabs
            v-if="!isEventKind"
            :model-value="direction"
            @update:model-value="changeDirection"
          />
          <DateStrip :dates="dateChips" :is-event="isEventKind" @select="changeDate" />
        </div>

        <FilterBar
          v-model:q="filters.q"
          v-model:terminal="filters.terminal"
          v-model:period="filters.period"
          v-model:status="filters.status"
          :terminal-options="terminalOptions"
          :is-event="isEventKind"
          :reset-disabled="!hasActiveFilters"
          @reset="resetFilters"
        />

        <div
          v-if="staleMessage"
          class="mt-3 rounded-2xl border border-amber-400/20 bg-amber-400/10 px-4 py-3 text-sm leading-relaxed text-amber-100"
        >
          {{ staleMessage }}
        </div>

        <div class="glass-panel mt-4 overflow-hidden">
          <div
            class="flex flex-wrap items-center justify-between gap-3 border-b border-white/5 px-5 py-4 sm:px-6"
          >
            <div class="min-w-0">
              <h2 class="text-base font-semibold text-white sm:text-lg">{{ boardTitle }}</h2>
              <p class="mt-0.5 text-xs text-slate-400 sm:text-sm">{{ boardSubtitle }}</p>
            </div>
            <button
              type="button"
              aria-label="Обновить расписание"
              :disabled="loading || refreshing"
              class="inline-flex h-10 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3.5 text-sm font-medium text-slate-200 transition hover:border-sky-400/40 hover:bg-sky-400/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 disabled:cursor-wait disabled:opacity-60"
              @click="refreshNow"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linecap="round"
                stroke-linejoin="round"
                class="h-4 w-4"
                :class="{ 'animate-spin': loading || refreshing }"
                aria-hidden="true"
              >
                <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />
              </svg>
              <span class="hidden sm:inline">Обновить</span>
            </button>
          </div>

          <div
            v-if="updateErrorMessage"
            class="border-b border-amber-400/10 bg-amber-400/[0.06] px-5 py-2.5 text-xs leading-relaxed text-amber-200 sm:px-6"
          >
            {{ updateErrorMessage }}
          </div>

          <ScheduleBoard
            :state="boardState"
            :items="filteredItems"
            :kind="kind"
            :error-message="error"
            :timezone="timezone"
            :flash-uids="flashUids"
            :nearest-date="nearestAvailableDate"
            @retry="retry"
            @reset-filters="resetFilters"
            @nearest-date="selectNearestDate"
          />

          <p class="sr-only" role="status" aria-live="polite">{{ announcement }}</p>

          <div
            class="flex flex-col gap-2 border-t border-white/5 px-5 py-4 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between sm:px-6"
          >
            <span>
              Источник:
              <template v-if="currentSources.length">
                <template v-for="(source, index) in currentSources" :key="source.id">
                  <a
                    v-if="source.url"
                    :href="source.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="text-slate-400 underline decoration-white/20 underline-offset-2 transition hover:text-sky-300"
                  >
                    {{ source.name }}
                  </a>
                  <span v-else>{{ source.name }}</span>
                  <span v-if="index < currentSources.length - 1"> · </span>
                </template>
              </template>
              <span v-else>—</span>
              · автообновление каждые {{ appConfig.pollIntervalSeconds }} сек
            </span>
            <span>Время местное ({{ timezone }})</span>
          </div>
        </div>
      </section>
    </main>

    <footer
      class="mt-10 flex flex-col gap-2 border-t border-white/5 pt-6 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between"
    >
      <p>{{ appConfig.appName }} · табло транспорта и событий</p>
      <p>
        Данные носят информационный характер.
        <a
          :href="appConfig.apiDocsUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="text-slate-400 underline decoration-white/20 underline-offset-2 transition hover:text-sky-300"
        >
          Приватный API
        </a>
      </p>
    </footer>
  </div>
</template>

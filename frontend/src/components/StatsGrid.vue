<script setup lang="ts">
import { computed } from "vue";
import type { Direction, StatsSummary } from "../types";

const props = defineProps<{
  stats: StatsSummary;
  direction: Direction;
  placeholder: boolean;
}>();

const completedLabel = computed(() =>
  props.direction === "arrival" ? "Прибыли" : "Вылетели",
);
</script>

<template>
  <div class="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
    <div class="glass-panel p-4 sm:p-5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">
          Всего рейсов
        </span>
        <span
          class="flex h-8 w-8 items-center justify-center rounded-xl border border-sky-400/15 bg-sky-400/10 text-sky-300"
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
            <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" />
          </svg>
        </span>
      </div>
      <div class="mt-3 font-mono text-3xl font-semibold tabular-nums text-white">
        {{ placeholder ? "—" : stats.total }}
      </div>
      <div class="mt-1 text-xs text-slate-500">на выбранную дату</div>
    </div>

    <div class="glass-panel p-4 sm:p-5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">
          Задерживаются
        </span>
        <span
          class="flex h-8 w-8 items-center justify-center rounded-xl border border-amber-400/15 bg-amber-400/10 text-amber-300"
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
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5l3 2" />
          </svg>
        </span>
      </div>
      <div class="mt-3 font-mono text-3xl font-semibold tabular-nums text-amber-200">
        {{ placeholder ? "—" : stats.delayed }}
      </div>
      <div class="mt-1 text-xs text-slate-500">по данным источника</div>
    </div>

    <div class="glass-panel p-4 sm:p-5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">
          Отменены
        </span>
        <span
          class="flex h-8 w-8 items-center justify-center rounded-xl border border-rose-400/15 bg-rose-400/10 text-rose-300"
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
            <circle cx="12" cy="12" r="9" />
            <path d="m15 9-6 6M9 9l6 6" />
          </svg>
        </span>
      </div>
      <div class="mt-3 font-mono text-3xl font-semibold tabular-nums text-rose-200">
        {{ placeholder ? "—" : stats.cancelled }}
      </div>
      <div class="mt-1 text-xs text-slate-500">отменённые рейсы</div>
    </div>

    <div class="glass-panel p-4 sm:p-5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">
          {{ completedLabel }}
        </span>
        <span
          class="flex h-8 w-8 items-center justify-center rounded-xl border border-emerald-400/15 bg-emerald-400/10 text-emerald-300"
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
            <path d="M20 6 9 17l-5-5" />
          </svg>
        </span>
      </div>
      <div class="mt-3 font-mono text-3xl font-semibold tabular-nums text-emerald-200">
        {{ placeholder ? "—" : stats.completed }}
      </div>
      <div class="mt-1 text-xs text-slate-500">по данным источника</div>
    </div>
  </div>
</template>

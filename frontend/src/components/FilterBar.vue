<script setup lang="ts">
import { ref } from "vue";
import type { PeriodFilter, StatusFilter } from "../types";

const q = defineModel<string>("q", { required: true });
const terminal = defineModel<string>("terminal", { required: true });
const period = defineModel<PeriodFilter>("period", { required: true });
const status = defineModel<StatusFilter>("status", { required: true });

defineProps<{
  terminalOptions: string[];
  isEvent?: boolean;
  resetDisabled: boolean;
}>();

const emit = defineEmits<{ reset: [] }>();

const searchInput = ref<HTMLInputElement | null>(null);

function clearSearch(): void {
  q.value = "";
  searchInput.value?.focus();
}

function onSearchKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && q.value) {
    event.preventDefault();
    clearSearch();
  }
}
</script>

<template>
  <div class="glass-panel mt-4 p-4 sm:p-5">
    <div class="flex flex-col gap-3 xl:flex-row xl:items-center">
      <label class="relative min-w-0 flex-1">
        <span class="sr-only">{{ isEvent ? "Поиск по событию" : "Поиск по рейсу" }}</span>
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.2-3.2" />
        </svg>
        <input
          ref="searchInput"
          v-model="q"
          type="search"
          autocomplete="off"
          spellcheck="false"
          :placeholder="
            isEvent ? 'Название, площадка или жанр' : 'Номер рейса, город или авиакомпания'
          "
          class="control-field pl-10 pr-10"
          @keydown="onSearchKeydown"
        />
        <button
          v-if="q"
          type="button"
          aria-label="Очистить поиск"
          class="absolute right-2.5 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-lg text-slate-500 transition hover:bg-white/10 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
          @click="clearSearch"
        >
          <svg
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linecap="round"
            class="h-4 w-4"
            aria-hidden="true"
          >
            <path d="m5 5 10 10M15 5 5 15" />
          </svg>
        </button>
      </label>

      <div
        class="grid grid-cols-2 gap-3 xl:flex xl:items-center"
        :class="isEvent ? 'md:grid-cols-2' : 'md:grid-cols-4'"
      >
        <label v-if="!isEvent">
          <span class="sr-only">Терминал или зона</span>
          <select
            v-model="terminal"
            class="select-field w-full xl:w-44"
            :disabled="terminalOptions.length === 0"
          >
            <option value="">Все терминалы / зоны</option>
            <option v-for="option in terminalOptions" :key="option" :value="option">
              {{ option }}
            </option>
          </select>
        </label>
        <label>
          <span class="sr-only">{{ isEvent ? "Время начала" : "Время вылета или прилёта" }}</span>
          <select v-model="period" class="select-field w-full xl:w-40">
            <option value="">Любое время</option>
            <option value="0-6">00:00 – 06:00</option>
            <option value="6-12">06:00 – 12:00</option>
            <option value="12-18">12:00 – 18:00</option>
            <option value="18-24">18:00 – 24:00</option>
          </select>
        </label>
        <label v-if="!isEvent">
          <span class="sr-only">Статус рейса</span>
          <select v-model="status" class="select-field w-full xl:w-44">
            <option value="">Все статусы</option>
            <option value="delayed">Задерживаются</option>
            <option value="cancelled">Отменены</option>
            <option value="completed">Завершены</option>
          </select>
        </label>
        <button
          type="button"
          :disabled="resetDisabled"
          class="inline-flex h-11 w-full items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 text-sm font-medium text-slate-300 transition hover:border-white/20 hover:bg-white/[0.07] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 disabled:cursor-not-allowed disabled:opacity-40 xl:w-auto"
          @click="emit('reset')"
        >
          Сбросить
        </button>
      </div>
    </div>
  </div>
</template>

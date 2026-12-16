<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from "vue";
import type { CityOption } from "../types";
import { normalizeSearch } from "../utils/format";

const model = defineModel<string>({ required: true });
const props = defineProps<{ cities: CityOption[] }>();

const listId = `city-list-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
const root = ref<HTMLDivElement | null>(null);
const trigger = ref<HTMLButtonElement | null>(null);
const input = ref<HTMLInputElement | null>(null);
const open = ref(false);
const query = ref("");
const activeIndex = ref(0);

const selectedCity = computed(() => props.cities.find((city) => city.id === model.value));

const filteredCities = computed(() => {
  const needle = normalizeSearch(query.value);
  if (!needle) return props.cities;
  return props.cities.filter((city) => {
    if (normalizeSearch(city.name).includes(needle) || city.id.includes(needle)) {
      return true;
    }
    return city.airportCodes.some((code) => code.toLowerCase().includes(needle));
  });
});

const activeOptionId = computed(() => {
  const city = filteredCities.value[activeIndex.value];
  return city ? optionId(city.id) : undefined;
});

function optionId(cityId: string): string {
  return `${listId}-option-${cityId}`;
}

function scrollActiveIntoView(): void {
  void nextTick(() => {
    if (!activeOptionId.value) return;
    document.getElementById(activeOptionId.value)?.scrollIntoView({ block: "nearest" });
  });
}

function openDropdown(): void {
  if (open.value) return;
  query.value = "";
  const selectedIndex = props.cities.findIndex((city) => city.id === model.value);
  activeIndex.value = selectedIndex >= 0 ? selectedIndex : 0;
  open.value = true;
  void nextTick(() => {
    input.value?.focus();
    scrollActiveIntoView();
  });
}

function closeDropdown(refocusTrigger = false): void {
  if (!open.value) return;
  open.value = false;
  query.value = "";
  if (refocusTrigger) {
    void nextTick(() => trigger.value?.focus());
  }
}

function toggleDropdown(): void {
  if (open.value) {
    closeDropdown(true);
  } else {
    openDropdown();
  }
}

function selectCity(cityId: string): void {
  if (model.value !== cityId) {
    model.value = cityId;
  }
  closeDropdown(true);
}

function moveActive(delta: number): void {
  const count = filteredCities.value.length;
  if (count === 0) return;
  activeIndex.value = (activeIndex.value + delta + count) % count;
  scrollActiveIntoView();
}

function onInputKeydown(event: KeyboardEvent): void {
  if (event.key === "ArrowDown") {
    event.preventDefault();
    moveActive(1);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    moveActive(-1);
  } else if (event.key === "Enter") {
    event.preventDefault();
    const city = filteredCities.value[activeIndex.value];
    if (city) selectCity(city.id);
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeDropdown(true);
  }
}

function onFocusOut(event: FocusEvent): void {
  if (!open.value) return;
  const next = event.relatedTarget as Node | null;
  if (!next || !root.value?.contains(next)) {
    closeDropdown(false);
  }
}

function onDocumentPointerDown(event: PointerEvent): void {
  if (!open.value) return;
  const target = event.target as Node | null;
  if (root.value && target && !root.value.contains(target)) {
    closeDropdown(false);
  }
}

function clearQuery(): void {
  query.value = "";
  input.value?.focus();
}

watch(query, () => {
  activeIndex.value = 0;
  void nextTick(scrollActiveIntoView);
});

onMounted(() => {
  document.addEventListener("pointerdown", onDocumentPointerDown);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocumentPointerDown);
});
</script>

<template>
  <div ref="root" class="relative" @focusout="onFocusOut">
    <button
      ref="trigger"
      type="button"
      class="inline-flex h-10 w-full min-w-[9rem] max-w-[15rem] items-center justify-between gap-2.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 text-sm text-slate-100 transition hover:border-sky-400/40 hover:bg-sky-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 sm:min-w-[11rem]"
      :class="{ 'border-sky-400/50 bg-sky-400/10': open }"
      aria-haspopup="listbox"
      :aria-expanded="open"
      aria-label="Выбрать город"
      @click="toggleDropdown"
    >
      <span class="flex min-w-0 items-center gap-2">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="h-4 w-4 shrink-0 text-sky-300"
          aria-hidden="true"
        >
          <path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 1 1 16 0Z" />
          <circle cx="12" cy="10" r="3" />
        </svg>
        <span class="truncate font-medium">{{ selectedCity?.name ?? "Город" }}</span>
      </span>
      <svg
        viewBox="0 0 20 20"
        fill="none"
        stroke="currentColor"
        stroke-width="1.7"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-4 w-4 shrink-0 text-slate-400 transition-transform"
        :class="{ 'rotate-180': open }"
        aria-hidden="true"
      >
        <path d="m5 7.5 5 5 5-5" />
      </svg>
    </button>

    <div
      v-if="open"
      class="absolute right-0 z-40 mt-2 w-72 overflow-hidden rounded-2xl border border-white/10 bg-slate-900/95 shadow-2xl shadow-slate-950/80 backdrop-blur-xl"
    >
      <div class="relative border-b border-white/5 p-2">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="pointer-events-none absolute left-5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.2-3.2" />
        </svg>
        <input
          ref="input"
          v-model="query"
          type="text"
          role="combobox"
          aria-label="Поиск города"
          aria-autocomplete="list"
          :aria-expanded="open"
          :aria-controls="listId"
          :aria-activedescendant="activeOptionId"
          autocomplete="off"
          spellcheck="false"
          placeholder="Начните вводить город…"
          class="h-10 w-full rounded-xl border border-white/10 bg-slate-950/70 pl-9 pr-8 text-sm text-slate-100 outline-none transition placeholder:text-slate-500 focus:border-sky-400/60 focus:ring-2 focus:ring-sky-400/20"
          @keydown="onInputKeydown"
        />
        <button
          v-if="query"
          type="button"
          tabindex="-1"
          aria-label="Очистить поиск"
          class="absolute right-4 top-1/2 inline-flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-slate-500 transition hover:bg-white/10 hover:text-slate-200"
          @click="clearQuery"
        >
          <svg
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linecap="round"
            class="h-3.5 w-3.5"
            aria-hidden="true"
          >
            <path d="m5 5 10 10M15 5 5 15" />
          </svg>
        </button>
      </div>

      <ul :id="listId" role="listbox" aria-label="Города" class="max-h-64 overflow-y-auto p-1.5">
        <li
          v-for="(city, index) in filteredCities"
          :id="optionId(city.id)"
          :key="city.id"
          role="option"
          :aria-selected="city.id === model"
          class="flex cursor-pointer items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-sm transition"
          :class="
            index === activeIndex
              ? 'bg-sky-400/15 text-white'
              : city.id === model
                ? 'bg-white/[0.06] text-white'
                : 'text-slate-300'
          "
          @mousedown.prevent
          @click="selectCity(city.id)"
          @mousemove="activeIndex = index"
        >
          <span class="flex min-w-0 items-center gap-2">
            <span class="truncate font-medium">{{ city.name }}</span>
            <svg
              v-if="city.id === model"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-3.5 w-3.5 shrink-0 text-sky-300"
              aria-hidden="true"
            >
              <path d="M20 6 9 17l-5-5" />
            </svg>
          </span>
          <span class="shrink-0 font-mono text-[10px] font-semibold tracking-wide text-slate-500">
            {{ city.airportCodes.join(" · ") }}
          </span>
        </li>
        <li
          v-if="filteredCities.length === 0"
          class="px-3 py-7 text-center text-sm text-slate-500"
        >
          Город не найден
        </li>
      </ul>

      <div class="border-t border-white/5 px-3 py-2 text-[11px] text-slate-500">
        Поиск по названию или коду аэропорта · ↑↓ выбрать · Enter открыть
      </div>
    </div>
  </div>
</template>

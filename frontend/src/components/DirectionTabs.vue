<script setup lang="ts">
import { ref } from "vue";
import type { Direction } from "../types";

const model = defineModel<Direction>({ required: true });

const arrivalButton = ref<HTMLButtonElement | null>(null);
const departureButton = ref<HTMLButtonElement | null>(null);

const baseClass =
  "inline-flex h-10 items-center justify-center gap-2 rounded-xl px-5 text-sm font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60";
const activeClass = "bg-sky-400 text-slate-950 shadow-lg shadow-sky-500/20";
const inactiveClass = "text-slate-400 hover:text-slate-100";

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const next: Direction = model.value === "arrival" ? "departure" : "arrival";
  model.value = next;
  (next === "arrival" ? arrivalButton.value : departureButton.value)?.focus();
}
</script>

<template>
  <div
    class="inline-flex self-start rounded-2xl border border-white/10 bg-slate-900/70 p-1.5"
    role="tablist"
    aria-label="Направление рейсов"
    @keydown="onKeydown"
  >
    <button
      ref="arrivalButton"
      type="button"
      role="tab"
      :aria-selected="model === 'arrival'"
      :tabindex="model === 'arrival' ? 0 : -1"
      :class="[baseClass, model === 'arrival' ? activeClass : inactiveClass]"
      @click="model = 'arrival'"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-4 w-4"
        aria-hidden="true"
      >
        <path d="M17 7 7 17M17 17H7V7" />
      </svg>
      Прилёт
    </button>
    <button
      ref="departureButton"
      type="button"
      role="tab"
      :aria-selected="model === 'departure'"
      :tabindex="model === 'departure' ? 0 : -1"
      :class="[baseClass, model === 'departure' ? activeClass : inactiveClass]"
      @click="model = 'departure'"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-4 w-4"
        aria-hidden="true"
      >
        <path d="M7 17 17 7M7 7h10v10" />
      </svg>
      Вылет
    </button>
  </div>
</template>

<script setup lang="ts">
import type { LocationOption } from "../types";

const model = defineModel<string>({ required: true });
defineProps<{ locations: LocationOption[] }>();

const baseClass =
  "inline-flex h-10 items-center gap-2 rounded-xl px-3.5 text-sm font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60";
const activeClass = "bg-sky-400 text-slate-950 shadow-lg shadow-sky-500/20";
const inactiveClass = "text-slate-400 hover:bg-white/5 hover:text-slate-100";
</script>

<template>
  <div
    class="inline-flex flex-wrap gap-1.5 rounded-2xl border border-white/10 bg-slate-900/70 p-1.5"
    role="group"
    aria-label="Аэропорт"
  >
    <button
      v-for="location in locations"
      :key="location.id"
      type="button"
      :aria-pressed="model === location.id"
      :title="`${location.name} · ${location.code}`"
      :class="[baseClass, model === location.id ? activeClass : inactiveClass]"
      @click="model = location.id"
    >
      <span
        class="rounded-md px-1.5 py-0.5 font-mono text-[10px] font-bold tracking-wide"
        :class="
          model === location.id
            ? 'bg-slate-950/15 text-slate-900'
            : 'bg-white/5 text-sky-300'
        "
      >
        {{ location.code }}
      </span>
      {{ location.name }}
    </button>
  </div>
</template>

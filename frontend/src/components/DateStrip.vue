<script setup lang="ts">
import type { DateChip } from "../types";
import { plural } from "../utils/format";

defineProps<{ dates: DateChip[]; isEvent?: boolean }>();
const emit = defineEmits<{ select: [date: string] }>();

const chipBase =
  "group flex shrink-0 flex-col items-start rounded-2xl border px-3.5 py-2 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60";
const chipActive =
  "border-sky-400/50 bg-sky-400/15 text-white shadow-[0_0_0_1px_rgba(56,189,248,0.12)]";
const chipInactive =
  "border-white/10 bg-slate-900/50 text-slate-300 hover:border-white/20 hover:bg-white/5";

function countLabel(count: number, isEvent = false): string {
  if (isEvent) {
    return count > 0
      ? `${count} ${plural(count, "событие", "события", "событий")}`
      : "нет событий";
  }
  return count > 0 ? `${count} ${plural(count, "рейс", "рейса", "рейсов")}` : "нет рейсов";
}
</script>

<template>
  <div
    class="flex flex-wrap gap-2 xl:justify-end"
    role="tablist"
    aria-label="Дата расписания"
  >
    <button
      v-for="chip in dates"
      :key="chip.key"
      type="button"
      role="tab"
      :aria-selected="chip.active"
      :class="[chipBase, chip.active ? chipActive : chipInactive]"
      @click="emit('select', chip.key)"
    >
      <span
        class="text-[10px] font-semibold uppercase tracking-[0.14em]"
        :class="chip.active ? 'text-sky-200' : 'text-slate-500'"
      >
        {{ chip.title }}
      </span>
      <span class="mt-0.5 flex items-center gap-2 text-sm font-semibold">
        <span>{{ chip.short }}</span>
        <span
          class="text-[11px] font-medium"
          :class="
            chip.active
              ? chip.count > 0
                ? 'text-sky-100/80'
                : 'text-sky-100/50'
              : chip.count > 0
                ? 'text-slate-400'
                : 'text-slate-600'
          "
        >
          {{ countLabel(chip.count, isEvent) }}
        </span>
      </span>
    </button>
  </div>
</template>

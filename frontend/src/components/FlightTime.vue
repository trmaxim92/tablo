<script setup lang="ts">
import { computed } from "vue";
import type { ScheduleItem } from "../types";
import { buildTimeView } from "../utils/format";

const props = withDefaults(
  defineProps<{
    item: ScheduleItem;
    timezone: string;
    sizeClass?: string;
  }>(),
  { sizeClass: "text-[15px]" },
);

const view = computed(() => buildTimeView(props.item, props.timezone));
</script>

<template>
  <div>
    <div class="flex items-baseline gap-2 font-semibold tabular-nums" :class="sizeClass">
      <span
        v-if="view.actual"
        class="font-mono text-slate-500 line-through decoration-slate-600 decoration-2"
      >
        {{ view.plan }}
      </span>
      <span class="font-mono" :class="view.actual ? view.accentClass : 'text-slate-100'">
        {{ view.actual ?? view.plan }}
      </span>
    </div>
    <div class="mt-1 text-xs text-slate-500">{{ view.secondary }}</div>
  </div>
</template>

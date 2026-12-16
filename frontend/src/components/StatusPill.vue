<script setup lang="ts">
import { computed } from "vue";
import type { ScheduleItem } from "../types";
import { statusLabel, statusStyle } from "../utils/format";

const props = defineProps<{
  item: Pick<ScheduleItem, "status" | "status_label">;
}>();

const style = computed(() => statusStyle(props.item.status));
const label = computed(() => statusLabel(props.item));
</script>

<template>
  <span
    class="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium"
    :class="style.pill"
  >
    <span class="h-1.5 w-1.5 shrink-0 rounded-full" :class="style.dot"></span>
    {{ label }}
  </span>
</template>

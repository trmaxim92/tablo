<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { SurgePeak, SurgeZone } from "../api";

const props = defineProps<{
  zones: SurgeZone[];
  peaks: SurgePeak[];
  centerLat: number;
  centerLon: number;
  rubles: boolean;
  radiusKm: number;
  legendMin?: number | null;
  legendMax?: number | null;
}>();

const emit = defineEmits<{
  pick: [lat: number, lon: number];
}>();

interface LeafletMap {
  setView(center: [number, number], zoom: number): LeafletMap;
  remove(): void;
  on(event: string, handler: (event: { latlng: { lat: number; lng: number } }) => void): void;
  fitBounds(bounds: unknown, options?: Record<string, unknown>): void;
}

interface LeafletGlobal {
  map(element: HTMLElement, options?: Record<string, unknown>): LeafletMap;
  tileLayer(url: string, options?: Record<string, unknown>): { addTo(map: LeafletMap): unknown };
  layerGroup(): { addTo(map: LeafletMap): unknown; clearLayers(): void; addLayer(layer: unknown): void };
  circleMarker(latlng: [number, number], options?: Record<string, unknown>): {
    bindPopup(html: string): unknown;
    addTo(target: unknown): unknown;
  };
  marker(latlng: [number, number], options?: Record<string, unknown>): {
    bindPopup(html: string): unknown;
    addTo(target: unknown): unknown;
  };
  divIcon(options: Record<string, unknown>): unknown;
  latLngBounds(coords: Array<[number, number]>): unknown;
}

const container = ref<HTMLDivElement | null>(null);
let map: LeafletMap | null = null;
let layer: { clearLayers(): void; addLayer(layer: unknown): void } | null = null;
let leaflet: LeafletGlobal | null = null;
let leafletPromise: Promise<LeafletGlobal> | null = null;

function loadLeaflet(): Promise<LeafletGlobal> {
  const existing = (window as unknown as { L?: LeafletGlobal }).L;
  if (existing) return Promise.resolve(existing);
  if (leafletPromise) return leafletPromise;
  leafletPromise = new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
    document.head.appendChild(css);
    const script = document.createElement("script");
    script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    script.async = true;
    script.onload = () => {
      const loaded = (window as unknown as { L?: LeafletGlobal }).L;
      if (loaded) resolve(loaded);
      else reject(new Error("Leaflet не загрузился"));
    };
    script.onerror = () => reject(new Error("Leaflet не загрузился"));
    document.head.appendChild(script);
  });
  return leafletPromise;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatValue(value: number): string {
  if (props.rubles) return `+${Math.round(value)} ₽`;
  return `×${value.toFixed(2)}`;
}

function colorFor(value: number, min: number, max: number): string {
  const t = max > min ? (value - min) / (max - min) : 0.5;
  const clamped = Math.max(0, Math.min(1, t));
  return `hsl(${Math.round((1 - clamped) * 120)}, 85%, 42%)`;
}

function draw(): void {
  if (!map || !layer || !leaflet) return;
  layer.clearLayers();
  const values = props.zones.map((zone) => zone.value);
  const hasLegendBounds =
    typeof props.legendMin === "number" &&
    typeof props.legendMax === "number" &&
    props.legendMax > props.legendMin;
  const min = hasLegendBounds
    ? (props.legendMin as number)
    : values.length
      ? Math.min(...values)
      : 0;
  const max = hasLegendBounds
    ? (props.legendMax as number)
    : values.length
      ? Math.max(...values)
      : 1;

  for (const zone of props.zones) {
    const color = colorFor(zone.value, min, max);
    const circle = leaflet.circleMarker([zone.lat, zone.lon], {
      radius: 6,
      weight: 1,
      color,
      fillColor: color,
      fillOpacity: 0.82,
    });
    circle.bindPopup(
      `<div style="font:600 14px system-ui;margin-bottom:4px">${formatValue(zone.value)}</div>` +
        `<div style="font:12px system-ui;color:#7b8595">${zone.lat.toFixed(4)}, ${zone.lon.toFixed(4)}</div>`,
    );
    layer.addLayer(circle);
  }

  for (const peak of props.peaks) {
    const label = formatValue(peak.value);
    const icon = leaflet.divIcon({
      className: "",
      html:
        `<div style="display:flex;align-items:center;justify-content:center;height:22px;padding:0 6px;` +
        `border-radius:11px;background:#d92d20;color:#fff;border:2px solid #fff;` +
        `font:700 11px/1 system-ui;white-space:nowrap;box-shadow:0 2px 6px rgba(15,26,46,.35)">${escapeHtml(label)}</div>`,
      iconSize: [68, 22],
      iconAnchor: [34, 11],
    });
    const marker = leaflet.marker([peak.lat, peak.lon], { icon });
    const address = peak.address || `${peak.bearing} · ${peak.distance_km} км`;
    marker.bindPopup(
      `<div style="font:700 15px system-ui;margin-bottom:4px">${escapeHtml(formatValue(peak.value))}</div>` +
        `<div style="font:12px system-ui;color:#5b6474;margin-bottom:4px">${escapeHtml(address)}</div>` +
        `<div style="font:12px system-ui;color:#98a2b3">${escapeHtml(peak.bearing)} · ${peak.distance_km} км</div>`,
    );
    layer.addLayer(marker);
  }
}

async function init(): Promise<void> {
  if (!container.value) return;
  try {
    leaflet = await loadLeaflet();
  } catch {
    return;
  }
  if (!container.value) return;
  map = leaflet.map(container.value, {
    zoomControl: false,
    attributionControl: false,
  }).setView([props.centerLat, props.centerLon], 12);
  leaflet
    .tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19 })
    .addTo(map);
  layer = leaflet.layerGroup().addTo(map) as {
    clearLayers(): void;
    addLayer(layer: unknown): void;
  };
  map.on("click", (event) => {
    emit("pick", event.latlng.lat, event.latlng.lng);
  });
  draw();
}

watch(
  () => [props.zones, props.peaks, props.rubles],
  () => {
    draw();
  },
  { deep: true },
);

watch(
  () => [props.centerLat, props.centerLon],
  () => {
    if (map) map.setView([props.centerLat, props.centerLon], 12);
  },
);

onMounted(() => {
  void init();
});

onBeforeUnmount(() => {
  if (map) {
    map.remove();
    map = null;
    layer = null;
  }
});
</script>

<template>
  <div ref="container" class="h-[300px] w-full overflow-hidden rounded-2xl"></div>
</template>

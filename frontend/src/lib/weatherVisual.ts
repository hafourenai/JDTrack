import type { HeatmapLayerSpecification } from 'maplibre-gl';

const levels = {
  none: { weight: 0, label: 'Tanpa hujan', color: '#475569' },
  light: { weight: .35, label: 'Ringan', color: '#0284C7' },
  moderate: { weight: .65, label: 'Sedang', color: '#1D4ED8' },
  heavy: { weight: .9, label: 'Lebat', color: '#1E40AF' },
  thunder: { weight: 1, label: 'Petir', color: '#254569' },
};
export const rainLegend = [levels.light, levels.moderate, levels.heavy, levels.thunder];

export function classifyRain(condition?: string | null) {
  const text = (condition ?? '').toLowerCase().replace(/\s+/g, ' ');
  const hasThunder = /\bpetir\b/.test(text);
  const isRain = /\b(hujan|gerimis|badai petir)\b/.test(text);
  const level = !isRain ? 'none' : hasThunder ? 'thunder' :
    /\b(lebat|ekstrem)\b/.test(text) ? 'heavy' :
    /\b(gerimis|ringan)\b/.test(text) ? 'light' : 'moderate';
  return { level, isRain, hasThunder, ...levels[level] };
}

export function motionAllowed(playing: boolean, reduced: boolean) {
  return playing && !reduced;
}

export function dropCount(width: number, sites: number, weight: number) {
  return sites ? Math.floor((width <= 480 ? 72 : 150) * weight / sites) : 0;
}

export function slant(v: { x: number; y: number } | null) {
  return v ? Math.max(-.32, Math.min(.32, v.x / 40)) : 0;
}

// Screen-space illustration only. No geographic boundary is provided.
const minRadius = 28, maxRadius = 132;
export function rainRadius(zoom: number) {
  return minRadius + (maxRadius - minRadius) * Math.max(0, Math.min(1, (zoom - 8) / 7));
}

export const rainSource = 'jd-weather-rain-src';
export const rainId = 'jd-weather-rain-tint';
export function rainLayer(dark: boolean): HeatmapLayerSpecification {
  return {
    id: rainId, type: 'heatmap', source: rainSource,
    paint: {
      'heatmap-weight': ['get', 'weight'],
      'heatmap-radius': ['interpolate', ['linear'], ['zoom'], 8, minRadius, 15, maxRadius],
      'heatmap-opacity': dark ? .32 : .28,
      'heatmap-color': ['interpolate', ['linear'], ['heatmap-density'],
        0, 'rgba(83,125,160,0)', .25, dark ? '#6491AC' : '#739BB6',
        1, dark ? '#86B6D1' : '#345F87'],
    },
  };
}

import type { CircleLayerSpecification, ExpressionSpecification } from 'maplibre-gl';

export type Hazard = 'earthquakes' | 'wildfires' | 'bmkg';
export type Mode = 'Normal' | 'FLIR' | 'NVG' | 'CRT';
export type Snapshot = {
  status: 'disabled' | 'unconfigured' | 'unavailable' | 'ok';
  features: GeoJSON.Feature<GeoJSON.Point>[];
  source: string;
  fetched_at: string | null;
};

const measure = (key: string): ExpressionSpecification =>
  ['to-number', ['coalesce', ['get', key], 0], 0];

export const paints: Record<Hazard, CircleLayerSpecification['paint']> = {
  earthquakes: {
    'circle-radius': ['interpolate', ['linear'], measure('mag'), 0, 4, 4, 8, 7, 16],
    'circle-color': ['step', measure('mag'), '#8254dc', 4, '#d33899', 6, '#be123c'],
    'circle-opacity': 0.83, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5,
  },
  bmkg: {
    'circle-radius': ['interpolate', ['linear'], measure('mag'), 0, 5, 4, 9, 7, 17],
    'circle-color': ['step', measure('mag'), '#087f8c', 4, '#a56014', 6, '#bd233a'],
    'circle-opacity': 0.8, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 2,
  },
  wildfires: {
    'circle-radius': ['interpolate', ['linear'], measure('frp'), 0, 4, 50, 6, 200, 9],
    'circle-color': ['step', measure('frp'), '#f97316', 50, '#dc4317', 200, '#a82010'],
    'circle-opacity': 0.8, 'circle-stroke-color': '#fff4cf', 'circle-stroke-width': 1,
  },
};

export function wib(value: string | number | null) {
  if (value == null || value === '') return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('id-ID', {
    timeZone: 'Asia/Jakarta', day: 'numeric', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }) + ' WIB';
}

export function details(kind: Hazard, source: string, p: Record<string, any>) {
  const field = (v: unknown, unit = '') => v == null ? '—' : String(v) + unit;
  const info = kind !== 'wildfires'
    ? [p.place || 'Gempa', 'Magnitudo ' + field(p.mag), 'Kedalaman ' + field(p.depth, ' km')]
    : ['Hotspot', 'Kecerahan ' + field(p.brightness, ' K'), 'Keyakinan ' + field(p.confidence),
       'FRP ' + field(p.frp, ' MW')];
  if (kind === 'bmkg' && p.felt) info.push('Dirasakan (MMI) · ' + p.felt);
  return [...info, wib(p.time), kind === 'bmkg' ? 'Sumber: BMKG' : source].join('\n');
}

export function safeShake(value: unknown) {
  return typeof value === 'string' && /^https:\/\/cdn\.bmkg\.go\.id\/[0-9]{14}\.mmi\.jpg$/.test(value)
    ? value : null;
}

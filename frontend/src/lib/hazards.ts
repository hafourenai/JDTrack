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

const depthColor: ExpressionSpecification = ['case', ['==', ['coalesce',['get','depth'],'missing'], 'missing'], '#64748b',
  ['step', measure('depth'), '#be123c', 60, '#a56014', 300, '#6d28d9']];

export const paints: Record<Hazard, CircleLayerSpecification['paint']> = {
  earthquakes: {
    'circle-radius': ['interpolate', ['linear'], measure('mag'), 0, 4, 4, 8, 7, 16],
    'circle-color': depthColor,
    'circle-opacity': 0.83, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5,
  },
  bmkg: {
    'circle-radius': ['interpolate', ['linear'], measure('mag'), 0, 5, 4, 9, 7, 17],
    'circle-color': depthColor,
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

export const modeLabels: Record<Mode, string> = {
  Normal: 'Normal', FLIR: 'Suhu', NVG: 'Cuaca & Angin', CRT: 'Gempa',
};

export const metrics = {
  off: 'Mati', temperature: 'Suhu (°C)', humidity: 'Kelembapan (%)',
  wind: 'Angin', condition: 'Kondisi / Hujan', combined: 'Kondisi + Angin',
};
export type Metric = keyof typeof metrics;
export function weatherView(metric: Metric, enabled: boolean) {
  const flow = enabled && (metric === 'wind' || metric === 'combined');
  const conditions = enabled && (metric === 'condition' || metric === 'combined');
  return { flow, conditions, heading: enabled && metric !== 'off' ? metrics[metric] : '' };
}

export function preset(mode: Mode) {
  const metric: Metric = mode === 'FLIR' ? 'temperature' : mode === 'NVG' ? 'combined' : 'off';
  return { metric, fire: mode === 'FLIR', alerts: mode === 'NVG', quakes: mode === 'CRT' };
}

export function feedError(status: string) {
  return status === 'ok' ? '' : status === 'disabled' ? 'Feed dinonaktifkan' :
    status === 'unconfigured' ? 'Belum dikonfigurasi' : 'Tidak tersedia';
}

export function points(features: GeoJSON.Feature[]) {
  return features.filter((f): f is GeoJSON.Feature<GeoJSON.Point> => {
    if (f?.geometry?.type !== 'Point' || !f.properties?.code) return false;
    const [x,y] = f.geometry.coordinates ?? [];
    return Number.isFinite(x) && Number.isFinite(y) && Math.abs(x) <= 180 && Math.abs(y) <= 90;
  });
}

export function wind(raw?: string | null) {
  const code = String(raw ?? '').trim().toUpperCase();
  const i = 'N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW'.split(' ').indexOf(code);
  const names = ['utara','utara timur laut','timur laut','timur timur laut','timur','timur tenggara',
    'tenggara','selatan tenggara','selatan','selatan barat daya','barat daya','barat barat daya',
    'barat','barat barat laut','barat laut','utara barat laut'];
  if (i < 0) return { angle: null, label: code === 'CALM' ? 'tenang' :
    ['VAR','VRB'].includes(code) ? 'berubah-ubah' : 'arah tidak diketahui' };
  return { angle: (i * 22.5 + 180) % 360, label: 'dari ' + names[i] + ' (' + code + ')' };
}

export function forecastText(p: import('../hooks/useBmkg').Forecast) {
  const unit = (n: number | null, suffix: string) => n == null ? 'tidak tersedia' : n + suffix;
  return [[p.village?.trim() || p.code, p.city?.trim()].filter(Boolean).join(', '), p.condition || 'Kondisi tidak tersedia',
    'Suhu ' + unit(p.temperature,' °C') + ', kelembapan ' + unit(p.humidity,'%'),
    'Angin ' + unit(p.wind,' km/jam') + ' ' + wind(p.direction).label,
    'Berlaku ' + wib(p.valid), 'Terbit ' + wib(p.issued), 'Sumber: BMKG'].join('\n');
}

export function newest(features: Snapshot['features']) {
  const time = (f: Snapshot['features'][number]) => new Date(f.properties?.time ?? '').getTime() || 0;
  return features.reduce<typeof features[number] | undefined>((a,b) => !a || time(b) > time(a) ? b : a, undefined);
}

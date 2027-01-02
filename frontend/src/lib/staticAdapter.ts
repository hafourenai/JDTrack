import type {
  CctvCamera,
  PatternItem,
  PatternPoint,
  PatternStopRef,
  RouteItem,
  RouteSchedule,
  StopItem,
} from '@/types/transit';

import { normalizeProvenance } from './journey';

export interface RawRoute extends RouteSchedule {
  route_id?: string;
  operator_code?: string;
  short_name?: string;
  long_name?: string;
  mode_category?: 'rail' | 'brt' | 'mixed' | string;
  mode?: string;
  traffic_weight?: number;
  color_hex?: string;
  color?: string;
}

export interface RawStop {
  stop_id?: string;
  name?: string;
  lon?: number;
  lat?: number;
  default_dwell_s?: number;
  routes?: string[];
  next_departures?: StopItem['next_departures'];
}

export interface RawPattern {
  pattern_id?: string;
  route_id?: string;
  direction_id?: number;
  coords?: Array<[number, number] | number[]>;
  cum_dist_m?: number[];
  total_length_m?: number;
  points?: PatternPoint[];
  stops?: PatternStopRef[];
  tj_offsets?: [number, number][];
}

export interface RawCamera {
  enabled?: boolean;
  camera_id?: string;
  name?: string;
  corridor?: string;
  zone?: string;
  operator?: string;
  lat?: number;
  lon?: number;
  bearing?: number | null;
  stream_type?: 'hls' | 'snapshot' | string;
  stream_url?: string;
  snapshot_url?: string | null;
  status?: 'online' | 'standby' | 'degraded' | 'offline' | string;
  stream_state?: 'live' | 'starting' | 'standby' | 'offline' | string;
  featured?: boolean;
  delivery_mode?: 'direct' | 'proxy_snapshot' | 'proxy_hls' | 'embed' | string;
  poll_ttl_sec?: number;
  checked_at?: string | null;
}

export interface RawCorePayload {
  routes?: RawRoute[];
  stops?: RawStop[];
}

export interface RawPatternsPayload {
  patterns?: RawPattern[];
}

export interface RawRestPayload {
  trips?: unknown[];
  stop_times?: unknown[];
  corridors?: unknown[];
  corridor_map?: unknown[];
  cameras?: RawCamera[];
  cctv?: RawCamera[];
}

function normalizeHexColor(raw?: string): string {
  if (!raw || typeof raw !== 'string') return '#3B82F6';
  const trimmed = raw.trim();
  if (!trimmed) return '#3B82F6';
  return trimmed.startsWith('#') ? trimmed : `#${trimmed}`;
}

export function resolveModeLabel(
  operatorCode?: string,
  routeId?: string,
  modeCategory?: string
): string {
  const token = `${operatorCode ?? ''} ${routeId ?? ''}`.trim().toUpperCase();
  if (token.includes('MRT')) return 'MRT';
  if (operatorCode === 'LRTJKT' || routeId?.startsWith('LRTJ:')) return 'LRTJ';
  if (token.includes('LRT')) return 'LRT';
  if (
    token.includes('KRL') ||
    token.includes('KCI') ||
    token.includes('COMMUTER') ||
    token.includes('KAI')
  ) {
    return 'KRL';
  }
  const upperRouteId = (routeId ?? '').trim().toUpperCase();
  if (upperRouteId.startsWith('TJ:JAK')) {
    return 'Feeder';
  }
  const op = (operatorCode ?? routeId ?? '').trim().toUpperCase();
  if (
    op.startsWith('TJ') ||
    op === 'TIJE' ||
    upperRouteId.startsWith('TJ:') ||
    token.includes('TRANSJAKARTA') ||
    token.includes('BRT')
  ) {
    return 'TransJakarta';
  }

  switch (modeCategory?.toLowerCase()) {
    case 'brt':
      return 'TransJakarta';
    case 'rail':
      return 'KRL';
    case 'mixed':
      return 'Feeder';
    default:
      return 'Transit';
  }
}

export function adaptPatterns(raw: RawPatternsPayload | null | undefined): PatternItem[] {
  const list = Array.isArray(raw?.patterns) ? raw.patterns : [];
  const adapted: PatternItem[] = [];

  for (const item of list) {
    if (!item || typeof item.pattern_id !== 'string' || typeof item.route_id !== 'string') {
      continue;
    }

    let points: PatternPoint[] = [];
    if (Array.isArray(item.coords) && Array.isArray(item.cum_dist_m)) {
      const len = Math.min(item.coords.length, item.cum_dist_m.length);
      for (let i = 0; i < len; i++) {
        const coord = item.coords[i];
        const dist = item.cum_dist_m[i];
        if (
          Array.isArray(coord) &&
          coord.length >= 2 &&
          Number.isFinite(coord[0]) &&
          Number.isFinite(coord[1]) &&
          Number.isFinite(dist)
        ) {
          points.push({ lon: coord[0], lat: coord[1], cum_dist_m: dist });
        }
      }
    } else if (Array.isArray(item.points)) {
      points = item.points.filter(
        (pt): pt is PatternPoint =>
          Boolean(pt) &&
          Number.isFinite(pt.lon) &&
          Number.isFinite(pt.lat) &&
          Number.isFinite(pt.cum_dist_m)
      );
    }

    if (points.length < 2) continue;

    adapted.push({
      pattern_id: item.pattern_id,
      route_id: item.route_id,
      direction_id: typeof item.direction_id === 'number' ? item.direction_id : undefined,
      total_length_m:
        typeof item.total_length_m === 'number'
          ? item.total_length_m
          : points[points.length - 1].cum_dist_m,
      points,
      tj_offsets: item.tj_offsets,
      stops: Array.isArray(item.stops) ? item.stops : undefined,
    });
  }

  return adapted;
}

export function adaptCore(
  rawCore: RawCorePayload | null | undefined,
  adaptedPatterns: PatternItem[] = []
): { routes: RouteItem[]; stops: StopItem[] } {
  const rawRoutes = Array.isArray(rawCore?.routes) ? rawCore.routes : [];
  const routes: RouteItem[] = [];
  const routeLabelById = new Map<string, string>();

  for (const r of rawRoutes) {
    if (!r || typeof r.route_id !== 'string') continue;
    const shortName = typeof r.short_name === 'string' && r.short_name ? r.short_name : r.route_id;
    const longName = typeof r.long_name === 'string' && r.long_name ? r.long_name : shortName;
    const inferred = resolveModeLabel(r.operator_code, r.route_id, r.mode_category);
    const mode = inferred === 'LRTJ' ? inferred : r.mode || inferred;

    routes.push({
      ...r,
      schedule_provenance: normalizeProvenance(r.schedule_provenance, r.route_id),
      route_id: r.route_id,
      short_name: shortName,
      long_name: longName,
      mode,
      mode_category: r.mode_category,
      operator_code: r.operator_code,
      traffic_weight: typeof r.traffic_weight === 'number' ? r.traffic_weight : undefined,
      color: normalizeHexColor(r.color_hex ?? r.color),
    });
    routeLabelById.set(r.route_id, shortName);
  }

  // Derive stop -> route labels from patterns because backend core.stops has no `routes` field.
  const stopRoutesMap = new Map<string, Set<string>>();
  for (const p of adaptedPatterns) {
    if (!Array.isArray(p.stops)) continue;
    const label = routeLabelById.get(p.route_id) ?? p.route_id;
    for (const s of p.stops) {
      if (!s || typeof s.stop_id !== 'string') continue;
      let set = stopRoutesMap.get(s.stop_id);
      if (!set) {
        set = new Set<string>();
        stopRoutesMap.set(s.stop_id, set);
      }
      set.add(label);
    }
  }

  const rawStops = Array.isArray(rawCore?.stops) ? rawCore.stops : [];
  const stops: StopItem[] = [];

  for (const s of rawStops) {
    if (
      !s ||
      typeof s.stop_id !== 'string' ||
      !Number.isFinite(s.lon) ||
      !Number.isFinite(s.lat)
    ) {
      continue;
    }

    const derived = stopRoutesMap.get(s.stop_id);
    const routeList = derived
      ? Array.from(derived)
      : Array.isArray(s.routes)
      ? s.routes.filter((x): x is string => typeof x === 'string')
      : [];

    stops.push({
      stop_id: s.stop_id,
      name: typeof s.name === 'string' && s.name ? s.name : s.stop_id,
      lon: s.lon as number,
      lat: s.lat as number,
      default_dwell_s: typeof s.default_dwell_s === 'number' ? s.default_dwell_s : undefined,
      routes: routeList,
      next_departures: Array.isArray(s.next_departures) ? s.next_departures : undefined,
    });
  }

  return { routes, stops };
}

export function adaptRest(rawRest: RawRestPayload | null | undefined, includeAll = false): { cameras: CctvCamera[] } {
  const source = Array.isArray(rawRest?.cameras)
    ? rawRest.cameras
    : Array.isArray(rawRest?.cctv)
    ? rawRest.cctv
    : [];

  const cameras: CctvCamera[] = [];
  for (const c of source) {
    if (
      !c || c.enabled === false || (!includeAll && c.featured === false) ||
      typeof c.camera_id !== 'string' ||
      !Number.isFinite(c.lat) ||
      !Number.isFinite(c.lon) ||
      typeof c.stream_url !== 'string'
    ) {
      continue;
    }
    const streamType: 'hls' | 'snapshot' = c.stream_type === 'snapshot' ? 'snapshot' : 'hls';
    const status: 'online' | 'standby' | 'degraded' | 'offline' =
      c.status === 'standby' || c.status === 'online' || c.status === 'offline' ? c.status : 'degraded';
    const deliveryMode =
      c.delivery_mode === 'direct' ||
      c.delivery_mode === 'proxy_snapshot' ||
      c.delivery_mode === 'proxy_hls' ||
      c.delivery_mode === 'embed'
        ? c.delivery_mode
        : undefined;

    cameras.push({
      camera_id: c.camera_id,
      name: typeof c.name === 'string' && c.name ? c.name : c.camera_id,
      corridor: typeof c.corridor === 'string' ? c.corridor : 'Jabodetabek',
      zone: typeof c.zone === 'string' ? c.zone : undefined,
      operator: typeof c.operator === 'string' ? c.operator : 'Publik',
      lat: c.lat as number,
      lon: c.lon as number,
      bearing: typeof c.bearing === 'number' ? c.bearing : null,
      stream_type: streamType,
      stream_url: c.stream_url,
      snapshot_url: typeof c.snapshot_url === 'string' ? c.snapshot_url : undefined,
      status,
      stream_state:
        c.stream_state === 'live' ||
        c.stream_state === 'starting' ||
        c.stream_state === 'standby' ||
        c.stream_state === 'offline'
          ? c.stream_state
          : status === 'standby'
          ? 'standby'
          : status === 'offline'
          ? 'offline'
          : status === 'online'
          ? 'live'
          : undefined,
      featured: c.featured,
      delivery_mode: deliveryMode,
      poll_ttl_sec: typeof c.poll_ttl_sec === 'number' ? c.poll_ttl_sec : undefined,
      checked_at: typeof c.checked_at === 'string' ? c.checked_at : null,
    });
  }

  return { cameras };
}

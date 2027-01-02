export type VehicleSource =
  | 'live_gps'
  | 'crowd'
  | 'schedule_traffic_sim'
  | 'schedule_sim';

export interface MetaResponse {
  connected: boolean;
  stream_active: boolean;
  active_vehicles: number;
  counts_by_source: Partial<Record<VehicleSource, number>>;
  counts_by_route?: Record<string, { live: number; est: number }>;
  static_version: string;
  server_time: string; // ISO-8601
}

export type ScheduleProvenance = 'synthetic_estimate' | 'headway_only' | 'gtfs_unverified' | 'verified_official' | 'kci_snapshot_unverified' | 'lrtj_snapshot_unverified' | 'gapeka_planned';

export interface RouteSchedule {
  schedule_provenance?: ScheduleProvenance;
  source_label?: string | null;
  source_url?: string | null;
  source_retrieved_at?: string | null;
  source_effective_from?: string | null;
  source_effective_until?: string | null;
  source_sha256?: string | null;
  license?: string | null;
  attribution?: string | null;
}

export interface VehicleState {
  is_estimated?: boolean;
  telemetry_status?: 'live_gps' | 'crowd_report' | 'schedule_estimated' | 'schedule_traffic_estimated' | 'unknown';
  schedule_provenance?: ScheduleProvenance;
  schedule_source_label?: string | null;
  schedule_effective_from?: string | null;
  schedule_effective_until?: string | null;
  schedule_attribution?: string | null;
  schedule_license?: string | null;
  vehicle_id: string;
  route_id: string;
  pattern_id: string;
  lat: number;
  lon: number;
  bearing: number;
  speed_mps: number;
  delay_sec: number; // backend range: -120..2700
  source: VehicleSource;
  confidence: number; // backend range: 0..1
  grid?: string;
  updated_at: string;
  // Enriched timetable & articulated rail fields
  mode_category?: 'rail' | 'brt' | 'mixed' | string;
  train_number?: string | null;
  headsign?: string | null;
  car_count?: number;
  car_count_verified?: boolean;
  car_length_m?: number;
  dist_m?: number;
  status?: 'STOPPED_AT' | 'IN_TRANSIT';
  prev_stop_name?: string | null;
  next_stop_name?: string | null;
  next_arrival_sec?: number | null;
  eta_next_stop_sec?: number | null;
}

export interface TjWindow {
  start: string; end: string; seconds: number; exact: boolean;
  days: number; since: string; until: string;
}

export interface RouteItem extends RouteSchedule {
  tj?: {
    category: string;
    catalogued: boolean;
    variants: {pattern: string; destination: string; windows: TjWindow[]}[];
  };
  route_id: string;
  short_name: string;
  long_name: string;
  mode: 'TransJakarta' | 'KRL' | 'MRT' | 'LRT' | 'Feeder' | string;
  mode_category?: 'rail' | 'brt' | 'mixed' | string;
  operator_code?: string;
  traffic_weight?: number;
  color: string; // normalized '#RRGGBB'
}

export interface StopItem {
  stop_id: string;
  name: string;
  lat: number;
  lon: number;
  default_dwell_s?: number;
  routes: string[];
  next_departures?: Array<{
    route_id: string;
    headsign: string;
    scheduled_time: string;
    delay_sec?: number;
  }>;
}

export interface PatternPoint {
  lon: number;
  lat: number;
  cum_dist_m: number;
}

export interface PatternStopRef {
  pickup?: boolean;
  dropoff?: boolean;
  stop_seq: number;
  stop_id: string;
  stop_dist_m: number;
  dwell_sec: number;
}

export interface PatternItem {
  pattern_id: string;
  route_id: string;
  direction_id?: number;
  total_length_m?: number;
  points: PatternPoint[];
  stops?: PatternStopRef[];
  tj_offsets?: [number, number][];
}

export interface CctvCamera {
  camera_id: string;
  name: string;
  corridor: string;
  zone?: string;
  operator: string;
  lat: number;
  lon: number;
  bearing?: number | null;
  stream_type: 'hls' | 'snapshot';
  stream_url: string;
  snapshot_url?: string | null;
  status: 'online' | 'standby' | 'degraded' | 'offline';
  stream_state?: 'live' | 'starting' | 'standby' | 'offline';
  featured?: boolean;
  delivery_mode?: 'direct' | 'proxy_snapshot' | 'proxy_hls' | 'embed';
  poll_ttl_sec?: number;
  checked_at?: string | null;
}

export type WsInboundMessage =
  | { type: 'tick' }
  | { type: 'hello'; protocol_version: number; static_version: string }
  | {
      type: 'feed';
      connected: boolean;
      stream_active: boolean;
      active_vehicles: number;
      counts_by_source: Partial<Record<VehicleSource, number>>;
      counts_by_route?: Record<string, { live: number; est: number }>;
    }
  | {
      type: 'snap';
      bbox: [number, number, number, number] | number[];
      vehicles: VehicleState[];
      truncated: boolean;
    }
  | {
      type: 'delta';
      vehicles: VehicleState[];
      removed: string[];
      truncated: boolean;
    }
  | { type: 'error'; code: string };

export interface TrafficCorridor {
  corridor_id: string;
  name: string;
  zone: string;
  coords: [number, number][];
  speed_mps: number;
  free_flow_mps: number;
  congestion_ratio: number;
  source: 'tomtom' | 'historical_mock' | string;
  updated_at: string;
}

export type NavTab = 'peta' | 'rute' | 'halte' | 'cctv';
export type ThemePreference = 'auto' | 'light' | 'dark';

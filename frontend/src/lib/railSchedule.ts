export type RailOperator = 'kci' | 'lrtj' | 'gapeka';

export type RailStop = {
  stop_id: string;
  name: string;
  primary_seconds: number;
  arrival_seconds: number | null;
  arrival_kind: 'official' | 'estimated';
  primary_estimated?: boolean;
  ready_seconds?: number;
};

export type RailItinerary = {
  officialKci?: boolean;
  continuesAs?: string;
  previousTrain?: string;
  vehicle_id: string;
  capture_date: string;
  origin: string;
  destination: string;
  stops: RailStop[];
};

function validSeconds(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}

function nullableSeconds(value: unknown): value is number | null {
  return value === null || validSeconds(value);
}

function parseStop(value: unknown, operator: RailOperator, terminal: boolean): RailStop | null {
  if (!value || typeof value !== 'object' ||
      !('stop_id' in value) || typeof value.stop_id !== 'string' ||
      !('name' in value) || typeof value.name !== 'string') return null;
  const { stop_id, name } = value;
  if (operator === 'kci') {
    if (!('source_seconds' in value) || !validSeconds(value.source_seconds) ||
        !('estimated_arrival_seconds' in value) || !nullableSeconds(value.estimated_arrival_seconds)) return null;
    return {stop_id, name, primary_seconds: value.source_seconds, arrival_seconds: value.estimated_arrival_seconds, arrival_kind: 'estimated'};
  }
  if (operator === 'gapeka') {
    if (!('arrival_seconds' in value) || !nullableSeconds(value.arrival_seconds) ||
        !('departure_seconds' in value) || !nullableSeconds(value.departure_seconds) ||
        !('time_estimated' in value) || typeof value.time_estimated !== 'boolean') return null;
    const arrival = value.arrival_seconds, departure = value.departure_seconds;
    const primary = terminal ? arrival : departure;
    if (primary === null) return null;
    return {stop_id, name, primary_seconds: primary, primary_estimated: value.time_estimated,
      arrival_seconds: terminal ? null : arrival, arrival_kind: value.time_estimated ? 'estimated' : 'official'};
  }
  if (!('source_arrival_seconds' in value) || !nullableSeconds(value.source_arrival_seconds) ||
      !('source_departure_seconds' in value) || !nullableSeconds(value.source_departure_seconds)) return null;
  const arrival = value.source_arrival_seconds;
  const departure = value.source_departure_seconds;
  if (terminal && arrival === null) return null;
  const primary = terminal ? arrival : departure ?? arrival;
  if (primary === null) return null;
  return {stop_id, name, primary_seconds: primary,
    arrival_seconds: !terminal && arrival !== departure && departure !== null ? arrival : null, arrival_kind: 'official'};
}

export function parseRailItinerary(value: unknown, operator: RailOperator): RailItinerary | null {
  if (!value || typeof value !== 'object' ||
      !('vehicle_id' in value) || typeof value.vehicle_id !== 'string' ||
      !('capture_date' in value) || typeof value.capture_date !== 'string' ||
      !('origin' in value) || typeof value.origin !== 'string' ||
      !('destination' in value) || typeof value.destination !== 'string' ||
      !('stops' in value) || !Array.isArray(value.stops) || value.stops.length < 2) return null;
  if (operator === 'gapeka' && (!('source' in value) || value.source !== 'gapeka_planned')) return null;
  if (operator === 'lrtj' && (!('source' in value) || value.source !== 'lrtj_snapshot')) return null;
  if (operator === 'kci' && (!('train_number' in value) || typeof value.train_number !== 'string')) return null;
  const stops: RailStop[] = [];
  for (let i = 0; i < value.stops.length; i++) {
    const row = parseStop(value.stops[i], operator, i === value.stops.length - 1);
    if (!row) return null;
    stops.push(row);
  }
  const official = operator === 'gapeka' && 'source_label' in value && value.source_label === 'Jadwal resmi KCI';
  if (official) {
    const first = value.stops[0].estimated_ready_seconds;
    if (validSeconds(first) && first < stops[0].primary_seconds && !('previous_train' in value && value.previous_train))
      stops[0].ready_seconds = first;
    for (let i=1; i<stops.length-1; i++) {
      const raw = value.stops[i], stop = stops[i], eta = raw.estimated_arrival_seconds;
      if (stop.arrival_seconds == null && raw.arrival_model === 'kci_dwell_v1' && validSeconds(eta)
          && eta > stops[i-1].primary_seconds && eta < stop.primary_seconds) {
        stop.arrival_seconds = eta;
        stop.arrival_kind = 'estimated';
      }
    }
  }
  const links = official ? {
    officialKci: true,
    continuesAs: 'continues_as' in value && typeof value.continues_as === 'string' ? value.continues_as : undefined,
    previousTrain: 'previous_train' in value && typeof value.previous_train === 'string' ? value.previous_train : undefined,
  } : {};
  return {...links, vehicle_id: value.vehicle_id, capture_date: value.capture_date, origin: value.origin, destination: value.destination, stops};
}

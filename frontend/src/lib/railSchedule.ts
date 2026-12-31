export type RailOperator = 'kci' | 'lrtj';

export type RailStop = {
  stop_id: string;
  name: string;
  primary_seconds: number;
  arrival_seconds: number | null;
  arrival_kind: 'official' | 'estimated';
};

export type RailItinerary = {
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
  if (operator === 'lrtj' && (!('source' in value) || value.source !== 'lrtj_snapshot')) return null;
  if (operator === 'kci' && (!('train_number' in value) || typeof value.train_number !== 'string')) return null;
  const stops: RailStop[] = [];
  for (let i = 0; i < value.stops.length; i++) {
    const row = parseStop(value.stops[i], operator, i === value.stops.length - 1);
    if (!row) return null;
    stops.push(row);
  }
  return {vehicle_id: value.vehicle_id, capture_date: value.capture_date, origin: value.origin, destination: value.destination, stops};
}

import type { PatternStopRef, VehicleState } from '@/types/transit';

export type TripPosition = {
  stops: readonly PatternStopRef[];
  distanceM: VehicleState['dist_m'];
  status: VehicleState['status'];
};

export type TripProgress =
  | { kind: 'unknown' }
  | { kind: 'at-stop'; index: number }
  | { kind: 'between'; from: number; to: number; fraction: number };

// The dated itinerary and vehicle pattern must have the same ordered stops.
// Do not infer a station from a name or replay the timetable against the clock.
export function tripProgress(
  itinerary: readonly { stop_id: string }[],
  position?: TripPosition,
): TripProgress {
  const unknown: TripProgress = { kind: 'unknown' };
  if (!position || typeof position.distanceM !== 'number' || !Number.isFinite(position.distanceM)) return unknown;
  const refs = [...position.stops].sort((a, b) => a.stop_seq - b.stop_seq);
  if (refs.length !== itinerary.length || refs.length < 2 ||
    refs.some((ref, i) => ref.stop_id !== itinerary[i].stop_id ||
      !Number.isFinite(ref.stop_dist_m) || (i > 0 && ref.stop_dist_m <= refs[i - 1].stop_dist_m))) return unknown;

  const distance = position.distanceM;
  if (distance < refs[0].stop_dist_m - 2 || distance > refs[refs.length - 1].stop_dist_m + 2) return unknown;
  const exact = refs.findIndex(ref => Math.abs(ref.stop_dist_m - distance) <= 2);
  if (exact >= 0 && (position.status === 'STOPPED_AT' || exact === refs.length - 1)) {
    return { kind: 'at-stop', index: exact };
  }
  const next = refs.findIndex(ref => ref.stop_dist_m > distance);
  if (next <= 0) return { kind: 'at-stop', index: next < 0 ? refs.length - 1 : 0 };
  const from = next - 1;
  const fraction = (distance - refs[from].stop_dist_m) / (refs[next].stop_dist_m - refs[from].stop_dist_m);
  return { kind: 'between', from, to: next, fraction: Math.max(0, Math.min(1, fraction)) };
}

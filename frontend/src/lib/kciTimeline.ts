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


type ModelSample = Pick<VehicleState,'vehicle_id'|'next_stop_name'|'next_arrival_sec'|
  'eta_next_stop_sec'|'delay_sec'|'updated_at'|'source'>;

// The simulator reports seconds relative to the service day and a countdown
// at updated_at. Never substitute a printed departure for a missing arrival.
export function railPrediction(vehicleId:string,stops:readonly {name:string}[],
  progress:TripProgress, sample:ModelSample|undefined, nowMs:number) {
  if(!sample || sample.vehicle_id!==vehicleId || progress.kind==='unknown' ||
    !['schedule_sim','schedule_traffic_sim'].includes(sample.source)) return null;
  const next=progress.kind==='between'?progress.to:progress.index+1;
  const station=stops[next]?.name;
  if(!station || sample.next_stop_name?.trim()!==station.trim()) return null;
  const {eta_next_stop_sec:eta,next_arrival_sec:scheduled,delay_sec:delay}=sample;
  if(eta==null || !Number.isInteger(eta) || eta<0 || scheduled==null ||
      !Number.isInteger(scheduled) || scheduled<0 || !Number.isFinite(delay)) return null;
  const start=Date.parse(vehicleId.split(':')[0]+'T00:00:00+07:00');
  const updated=Date.parse(sample.updated_at);
  const predicted=Math.round(scheduled+delay);
  const target=start+predicted*1000;
  if(!Number.isFinite(target+updated+nowMs) || predicted<0 ||
     Math.abs(target-updated-eta*1000)>1500 || nowMs-updated>60000 ||
     updated-nowMs>30000 || nowMs>=target) return null;
  return {index:next,station,seconds:predicted,remaining:Math.max(0,Math.ceil((target-nowMs)/1000))};
}

// Only project actual arrival offsets supplied by the model, never departures.
export function timelineEta(prediction: ReturnType<typeof railPrediction>, index: number,
  modelArrival: number | null, delay?: number) {
  if (!prediction || index < prediction.index) return null;
  if (index === prediction.index) return prediction.seconds;
  if (modelArrival == null || delay == null || !Number.isFinite(delay)) return null;
  const seconds = Math.round(modelArrival + delay);
  return seconds > prediction.seconds ? seconds : null;
}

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

import type { PatternItem, StopItem, VehicleState } from '@/types/transit';

export function telemetry(vehicle: Pick<VehicleState, 'source' | 'train_number'>) {
  const realtime = vehicle.source === 'live_gps';
  const traffic = vehicle.source === 'schedule_traffic_sim';
  const isSimulated = traffic || vehicle.source === 'schedule_sim';
  return {
    realtime, isSimulated, scheduleVerified: false,
    trainNumber: realtime ? vehicle.train_number?.trim() || undefined : undefined,
    label: isSimulated ? (traffic ? 'Simulasi · GTFS belum terverifikasi' : 'Simulasi · jadwal belum resmi') :
      realtime ? 'Telemetri GPS langsung' : 'Laporan pengguna',
    notice: isSimulated ? (traffic ? 'Data GTFS belum terverifikasi. Jam tiba dan ETA disembunyikan.' :
      'Jadwal operator resmi belum tersedia. Jam tiba dan ETA disembunyikan.') :
      realtime ? 'Posisi dari telemetri GPS langsung.' : 'Lokasi dilaporkan pengguna; bukan jadwal resmi operator.',
  };
}

export function journey(vehicle: VehicleState, pattern: PatternItem | undefined,
  stops: ReadonlyMap<string, StopItem>, rail: boolean) {
  const refs = [...(pattern?.stops ?? [])].sort((a,b) => a.stop_seq - b.stop_seq);
  const names = refs.map(ref => {
    const name = stops.get(ref.stop_id)?.name.trim();
    return name && name !== ref.stop_id ? name : undefined;
  });
  const dist = vehicle.dist_m;
  const index = dist == null || !Number.isFinite(dist) ? -1 :
    refs.findIndex(ref => ref.stop_dist_m >= dist);
  const here = index >= 0 && refs[index].stop_dist_m === dist;
  // During dwell the feed places the occupied stop in prev_stop_name.
  const stopped = vehicle.status === 'STOPPED_AT';
  const reported = vehicle.prev_stop_name?.trim();
  const previous = index < 0 && dist != null && Number.isFinite(dist) ? names[names.length-1] : names[index-1];
  return {
    noun: rail ? 'Stasiun' : 'Halte',
    origin: names.find(Boolean),
    destination: vehicle.headsign?.trim() || [...names].reverse().find(Boolean),
    previous: stopped || (here && index === 0) ? previous : reported || previous,
    current: (stopped && reported) || (here ? names[index] : undefined),
    next: vehicle.next_stop_name?.trim() || names[here ? index+1 : index],
    eta: telemetry(vehicle).realtime ? vehicle.eta_next_stop_sec ?? undefined : undefined,
    arrival: telemetry(vehicle).realtime ? vehicle.next_arrival_sec ?? undefined : undefined,
  };
}


export const DEFAULT_SHOW_ESTIMATED = false;
export function visibleVehicle(vehicle: Pick<VehicleState, 'source'>, showEstimated: boolean) {
  return showEstimated || !telemetry(vehicle).isSimulated;
}
export function visibleSelection<T extends Pick<VehicleState, 'source'>>(vehicle: T | null, showEstimated: boolean): T | null {
  return vehicle && visibleVehicle(vehicle, showEstimated) ? vehicle : null;
}

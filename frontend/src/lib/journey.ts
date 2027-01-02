import type { PatternItem, ScheduleProvenance, StopItem, VehicleState } from '@/types/transit';

export function normalizeProvenance(value?: unknown, routeId?: string): ScheduleProvenance {
  if (value === 'verified_official' || value === 'headway_only' || value === 'gtfs_unverified' || value === 'kci_snapshot_unverified' || value === 'lrtj_snapshot_unverified' || value === 'gapeka_planned') return value;
  return value == null && routeId?.startsWith('TJ:') ? 'gtfs_unverified' : 'synthetic_estimate';
}

type Observation = Partial<VehicleState> & Pick<VehicleState, 'source'>;

function validDate(day: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return false;
  const parsed = new Date(day + 'T00:00:00Z');
  return Number.isFinite(+parsed) && parsed.toISOString().slice(0,10) === day;
}

export function isScheduleCurrentlyEffective(v: Observation, day: string) {
  const start = v.schedule_effective_from, end = v.schedule_effective_until;
  return v.schedule_provenance === 'verified_official' && validDate(day) &&
    (start == null || (validDate(start) && start <= day)) &&
    (end == null || (validDate(end) && day <= end));
}

export function telemetry(vehicle: Observation, referenceDate?: string) {
  const realtime = vehicle.source === 'live_gps';
  const isSimulated = vehicle.source === 'schedule_sim' || vehicle.source === 'schedule_traffic_sim';
  const kind = normalizeProvenance(vehicle.schedule_provenance, vehicle.route_id);
  let scheduleVerified = false;
  let label = 'Simulasi · jadwal belum resmi';
  let notice = 'Jadwal operator resmi belum tersedia.';
  if (realtime) {
    label = 'Telemetri GPS langsung';
    notice = 'Posisi dari telemetri GPS langsung.';
  } else if (vehicle.source === 'crowd') {
    label = 'Laporan pengguna';
    notice = 'Lokasi dilaporkan pengguna.';
  } else if (kind === 'verified_official') {
    const today = referenceDate ?? new Date(Date.now() + 7 * 3600000).toISOString().slice(0,10);
    scheduleVerified = isSimulated && isScheduleCurrentlyEffective(vehicle, today);
    if (scheduleVerified) {
      label = ['Estimasi posisi dari jadwal resmi', vehicle.schedule_source_label].filter(Boolean).join(' · ');
      notice = vehicle.schedule_effective_from ? 'Berlaku mulai ' + vehicle.schedule_effective_from : 'Jadwal resmi operator.';
      if (vehicle.schedule_effective_until) notice += ' hingga ' + vehicle.schedule_effective_until;
    } else {
      notice = vehicle.schedule_effective_until && vehicle.schedule_effective_until < today ?
        'Jadwal resmi telah kedaluwarsa.' : 'Jadwal resmi belum berlaku.';
    }
  } else if (kind === 'gtfs_unverified') {
    label = 'Simulasi · GTFS belum terverifikasi';
    notice = 'Data GTFS belum terverifikasi.';
  } else if (kind === 'headway_only') {
    notice = 'Operator hanya menerbitkan interval layanan.';
  }
  const capturedDay = vehicle.schedule_effective_from ?? '';
  const kciSnapshot = kind === 'kci_snapshot_unverified' && isSimulated && validDate(capturedDay) &&
    vehicle.schedule_effective_until === capturedDay && vehicle.vehicle_id?.startsWith(capturedDay + ':kci:');
  if (kind === 'kci_snapshot_unverified') {
    label = 'Estimasi posisi - snapshot KCI';
    notice = 'Snapshot parsial ' + (capturedDay || 'tanpa tanggal') + '; hari layanan belum terverifikasi, bukan GPS langsung.';
    if (!kciSnapshot) notice += ' Nomor KA disembunyikan karena tanggal snapshot tidak cocok.';
  }
  const lrtjSnapshot = kind === 'lrtj_snapshot_unverified' && isSimulated && validDate(capturedDay) &&
    vehicle.schedule_effective_until === capturedDay && vehicle.vehicle_id?.startsWith(capturedDay + ':lrtj:' + capturedDay + ':');
  if (kind === 'lrtj_snapshot_unverified') {
    label = 'Perkiraan posisi dari jadwal LRT Jakarta';
    notice = 'Jadwal operator ditangkap ' + (capturedDay || 'tanpa tanggal') + '; hari layanan belum dipastikan. Bukan GPS.';
  }
  const planDay = vehicle.vehicle_id?.split(':')[0] ?? '';
  const planEnd = vehicle.schedule_effective_until ?? '';
  const gapekaPlanned = kind === 'gapeka_planned' && isSimulated && validDate(planDay) &&
    validDate(capturedDay) && validDate(planEnd) && capturedDay <= planDay && planDay <= planEnd &&
    vehicle.vehicle_id?.startsWith(planDay + ':gapeka:');
  if (kind === 'gapeka_planned') {
    label = 'Estimasi dari jadwal rencana GAPEKA';
    notice = 'Jadwal resmi GAPEKA 2026; layanan hari ini belum dikonfirmasi. Posisi dan jam di stasiun tanpa waktu tercetak adalah perkiraan, bukan GPS.';
  }
  if (gapekaPlanned && vehicle.schedule_source_label === 'Jadwal resmi KCI') {
    label = 'Estimasi berdasarkan jadwal resmi';
    notice = 'Jadwal resmi KCI. Posisi dihitung dari jadwal, bukan GPS.';
  }
  const kciPreview = process.env.NEXT_PUBLIC_KCI_PREVIEW === '1' && isSimulated &&
    vehicle.schedule_source_label === 'KCI timetable snapshot; pilot, not verified service day';
  if (kciPreview) {
    label = 'Preview lokal - snapshot jadwal KCI';
    notice = 'Nomor KA dari snapshot; layanan tanggal ini belum terverifikasi. Posisi, waktu berhenti, dan kecepatan merupakan estimasi.';
  }
  if (gapekaPlanned && vehicle.schedule_source_label === 'Jadwal resmi KCI' || kciSnapshot) {
    notice += ' Prediksi tiba mengikuti model perjalanan.';
  } else if (lrtjSnapshot || gapekaPlanned) notice += ' Rincian jadwal tersedia; ETA langsung tidak tersedia.';
  else if (isSimulated && !scheduleVerified) notice += ' Jam tiba dan ETA disembunyikan.';
  const tj = kind === 'gtfs_unverified' && vehicle.route_id?.startsWith('TJ:');
  const credit = vehicle.schedule_attribution || (tj ? 'PT Transportasi Jakarta' : '');
  const license = vehicle.schedule_license || (tj ? 'CC BY 4.0' : '');
  if (credit) notice += ' ' + credit + (license ? ' (' + license + ')' : '');
  return {realtime, isSimulated, scheduleVerified, kciSnapshot: Boolean(kciSnapshot || kciPreview), lrtjSnapshot: Boolean(lrtjSnapshot), gapekaPlanned: Boolean(gapekaPlanned), label, notice,
    trainNumber: realtime || scheduleVerified || kciPreview || kciSnapshot || gapekaPlanned ? vehicle.train_number?.trim() || undefined : undefined};
}

export function journey(vehicle: VehicleState, pattern: PatternItem | undefined,
  stops: ReadonlyMap<string, StopItem>, rail: boolean) {
  const trust = telemetry(vehicle);
  const canShowTimes = trust.realtime || trust.scheduleVerified;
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
    eta: canShowTimes ? vehicle.eta_next_stop_sec ?? undefined : undefined,
    arrival: canShowTimes ? vehicle.next_arrival_sec ?? undefined : undefined,
  };
}


export const DEFAULT_SHOW_ESTIMATED = true;
export function visibleVehicle(vehicle: Pick<VehicleState, 'source'>, showEstimated: boolean) {
  return showEstimated || !telemetry(vehicle).isSimulated;
}
export function visibleSelection<T extends Pick<VehicleState, 'source'>>(vehicle: T | null, showEstimated: boolean): T | null {
  return vehicle && visibleVehicle(vehicle, showEstimated) ? vehicle : null;
}

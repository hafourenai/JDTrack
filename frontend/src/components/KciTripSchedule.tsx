'use client';

import { useEffect, useState } from 'react';
import { API_BASE } from '@/lib/env';

type ItineraryStop = {
  stop_id: string;
  name: string;
  source_seconds: number;
  estimated_arrival_seconds: number | null;
};
type Itinerary = {
  vehicle_id: string;
  train_number: string;
  capture_date: string;
  origin: string;
  destination: string;
  stops: ItineraryStop[];
};
type Loading = { kind: 'loading' } | { kind: 'failed' } | { kind: 'ready'; data: Itinerary };

function validSeconds(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}

function isStop(value: unknown): value is ItineraryStop {
  if (!value || typeof value !== 'object') return false;
  return 'stop_id' in value && typeof value.stop_id === 'string' &&
    'name' in value && typeof value.name === 'string' &&
    'source_seconds' in value && validSeconds(value.source_seconds) &&
    'estimated_arrival_seconds' in value &&
    (value.estimated_arrival_seconds === null || validSeconds(value.estimated_arrival_seconds));
}

function isItinerary(value: unknown): value is Itinerary {
  if (!value || typeof value !== 'object') return false;
  return 'vehicle_id' in value && typeof value.vehicle_id === 'string' &&
    'train_number' in value && typeof value.train_number === 'string' &&
    'capture_date' in value && typeof value.capture_date === 'string' &&
    'origin' in value && typeof value.origin === 'string' &&
    'destination' in value && typeof value.destination === 'string' &&
    'stops' in value && Array.isArray(value.stops) && value.stops.length >= 2 && value.stops.every(isStop);
}

export function serviceTime(seconds: number) {
  const day = Math.floor(seconds / 86400);
  const clock = new Date((seconds % 86400) * 1000).toISOString().slice(11, 19);
  return clock + (day ? ` (+${day} hari)` : '');
}

export function KciTripSchedule({ vehicleId }: { vehicleId: string }) {
  const [state, setState] = useState<Loading>({ kind: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: 'loading' });
    fetch(`${API_BASE}/api/kci/trip?vehicle_id=${encodeURIComponent(vehicleId)}`, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error('Itinerary unavailable');
        const data: unknown = await response.json();
        if (!isItinerary(data) || data.vehicle_id !== vehicleId) throw new Error('Wrong itinerary');
        if (!controller.signal.aborted) setState({ kind: 'ready', data });
      })
      .catch(() => { if (!controller.signal.aborted) setState({ kind: 'failed' }); });
    return () => controller.abort();
  }, [vehicleId, attempt]);

  return <section aria-label="Rincian jadwal KCI" className="rounded-xl border border-outline bg-surface-container/40 p-3 text-xs space-y-2">
    <h3 className="font-semibold text-on-surface">Rincian perjalanan</h3>
    {state.kind === 'loading' && <p role="status">Memuat jadwal kereta...</p>}
    {state.kind === 'failed' && <p role="status">Rincian snapshot belum tersedia. <button type="button" className="underline text-primary" onClick={() => setAttempt(n => n + 1)}>Coba lagi</button></p>}
    {state.kind === 'ready' && <>
      <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
        <div><span className="text-on-surface-variant">Asal</span><strong className="block">{state.data.origin}</strong><span className="tabular-nums font-mono">{serviceTime(state.data.stops[0].source_seconds)}</span></div>
        <span aria-hidden="true" className="text-on-surface-variant">&rarr;</span>
        <div className="text-right"><span className="text-on-surface-variant">Tujuan akhir</span><strong className="block">{state.data.destination}</strong><span className="tabular-nums font-mono">{serviceTime(state.data.stops[state.data.stops.length - 1].source_seconds)}</span></div>
      </div>
      <p className="text-[11px] text-on-surface-variant">KA {state.data.train_number} / Snapshot KCI {state.data.capture_date} / WIB</p>
      <div className="max-h-60 overflow-y-auto custom-scroll rounded-lg border border-outline">
        <table className="w-full text-left text-[11px] tabular-nums">
          <caption className="sr-only">Jadwal perjalanan per stasiun dari snapshot KCI, WIB</caption>
          <thead className="sticky top-0 bg-surface-container text-on-surface-variant">
            <tr><th className="p-2">Stasiun</th><th className="p-2">Tiba (estimasi)</th><th className="p-2">Waktu KCI</th></tr>
          </thead>
          <tbody>{state.data.stops.map((stop, i) => <tr key={`${i}:${stop.stop_id}`} className="border-t border-outline/50">
            <td className="px-2 py-1.5"><span className="text-on-surface-variant mr-1">{i + 1}.</span>{stop.name}</td>
            <td className="px-2 py-1.5 font-mono">{stop.estimated_arrival_seconds == null ? '-' : `~${serviceTime(stop.estimated_arrival_seconds)}`}</td>
            <td className="px-2 py-1.5 font-mono font-medium">{serviceTime(stop.source_seconds)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="text-[11px] text-on-surface-variant">Waktu KCI disalin dari snapshot. Tiba bertanda ~ dihitung oleh model karena sumber hanya mencatat satu waktu per stasiun. Waktu awal/akhir ditampilkan apa adanya; bukan posisi atau kedatangan langsung.</p>
    </>}
  </section>;
}

'use client';

import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { tripProgress, type TripPosition } from '@/lib/kciTimeline';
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

function Clock({ seconds }: { seconds: number }) {
  const day = Math.floor(seconds / 86400);
  return <span className="inline-flex items-baseline justify-end gap-1 flex-wrap">
    <span className="font-mono tabular-nums whitespace-nowrap">{serviceTime(seconds).split(' ')[0]}</span>
    {day > 0 && <span className="text-[9px] text-on-surface-variant whitespace-nowrap">+{day} hari</span>}
  </span>;
}

export function KciTripSchedule({ vehicleId, position, routeColor }: {
  vehicleId: string; position?: TripPosition; routeColor?: string;
}) {
  const [state, setState] = useState<Loading>({ kind: 'loading' });
  const [attempt, setAttempt] = useState(0);
  const listRef = useRef<HTMLOListElement>(null);
  const focusRef = useRef<HTMLLIElement>(null);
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

  const data = state.kind === 'ready' ? state.data : null;
  const progress = tripProgress(data?.stops ?? [], position);
  const focusIndex = progress.kind === 'between' ? progress.to : progress.kind === 'at-stop' ? progress.index : -1;
  const progressIndex = progress.kind === 'between' ? progress.from + progress.fraction :
    progress.kind === 'at-stop' ? progress.index : null;
  const goToPosition = () => {
    const list = listRef.current, row = focusRef.current;
    if (!list || !row) return;
    const top = row.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop;
    list.scrollTo({ top: Math.max(0, top - list.clientHeight / 3),
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  };
  useEffect(() => {
    if (focusIndex < 0) return;
    // Follow the selected leg only when the next stop changes, not on every tick.
    goToPosition();
  }, [focusIndex, vehicleId]);

  const routeStyle = { '--trip-route': routeColor || 'rgb(var(--primary))' } as CSSProperties;
  return <section aria-label="Rincian jadwal KCI" style={routeStyle} className="min-w-0 text-xs space-y-3">
    {state.kind === 'loading' && <p role="status" className="rounded-xl p-3 bg-surface-container">Memuat jadwal kereta...</p>}
    {state.kind === 'failed' && <p role="status" className="rounded-xl p-3 bg-surface-container">Rincian snapshot belum tersedia. <button type="button" className="underline text-primary" onClick={() => setAttempt(n => n + 1)}>Coba lagi</button></p>}
    {data && <>
      <div className="rounded-xl border border-outline bg-surface-container/40 px-3 py-3">
        <div className="flex items-center justify-between gap-2 text-[10px] text-on-surface-variant mb-2">
          <span className="font-semibold uppercase tracking-wider">Rute perjalanan</span>
          <span className="whitespace-nowrap">WIB</span>
        </div>
        <div className="grid grid-cols-[minmax(0,1fr)_36px_minmax(0,1fr)] items-center gap-2">
          <div className="min-w-0"><span className="text-[10px] text-on-surface-variant">Asal</span><strong className="block text-sm leading-tight break-words">{data.origin}</strong><span className="block mt-1"><Clock seconds={data.stops[0].source_seconds} /></span></div>
          <div aria-hidden="true" className="flex items-center gap-1"><span className="h-2 w-2 rounded-full shrink-0 border-2" style={{borderColor:'var(--trip-route)'}}/><span className="h-px flex-1 bg-outline"/><span className="h-2 w-2 rounded-full shrink-0" style={{background:'var(--trip-route)'}}/></div>
          <div className="text-right min-w-0"><span className="text-[10px] text-on-surface-variant">Tujuan akhir</span><strong className="block text-sm leading-tight break-words">{data.destination}</strong><span className="block mt-1"><Clock seconds={data.stops[data.stops.length - 1].source_seconds} /></span></div>
        </div>
        {progress.kind !== 'unknown' && progressIndex !== null && <div className="border-t border-outline/70 pt-3 mt-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold min-w-0">{progress.kind === 'at-stop' ? `Di ${data.stops[progress.index].name}` : `Menuju ${data.stops[progress.to].name}`}</span>
            <span className="shrink-0 text-[10px] font-mono text-on-surface-variant">{Math.floor(progressIndex) + 1}/{data.stops.length}</span>
          </div>
          <div aria-label="Kemajuan estimasi perjalanan" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(100*progressIndex/(data.stops.length-1))} className="h-1.5 overflow-hidden rounded-full bg-outline/50">
            <div className="h-full rounded-full transition-[width] duration-700 ease-linear motion-reduce:transition-none" style={{width:`${100*progressIndex/(data.stops.length-1)}%`,background:'var(--trip-route)'}}/>
          </div>
          <p className="text-[10px] text-on-surface-variant">Posisi model berdasarkan jadwal</p>
        </div>}
      </div>
      <div className="flex items-center justify-between gap-2">
        <div><h3 className="font-semibold text-on-surface">Urutan stasiun</h3><p className="text-[10px] text-on-surface-variant mt-0.5">{data.stops.length} stasiun / Waktu KCI (WIB)</p></div>
        {focusIndex >= 0 && <button type="button" onClick={goToPosition} className="text-[10px] text-primary font-semibold px-2 py-1.5 rounded-lg border border-outline hover:bg-primary-container shrink-0">Ke posisi kereta</button>}
      </div>
      <ol ref={listRef} aria-label="Jadwal perjalanan per stasiun" className="max-h-[300px] overflow-y-auto custom-scroll rounded-xl border border-outline/70 px-2 py-1">
        {data.stops.map((stop, i) => {
          const passed = progress.kind === 'at-stop' ? i < progress.index : progress.kind === 'between' && i <= progress.from;
          const active = progress.kind === 'at-stop' && i === progress.index;
          const next = progress.kind === 'between' && i === progress.to;
          const segment = progress.kind === 'between' && i === progress.from ? progress.fraction : passed ? 1 : 0;
          return <li key={`${i}:${stop.stop_id}`} ref={i === focusIndex ? focusRef : undefined}
            aria-current={active || next ? 'step' : undefined} className={`relative grid grid-cols-[18px_minmax(0,1fr)_auto] gap-x-2 px-1.5 py-2.5 min-h-[52px] rounded-lg transition-colors duration-300 motion-reduce:transition-none ${active || next ? 'bg-primary-container/50' : ''}`}>
            {/* Rail and stop share a row-relative anchor. Each segment reaches the next stop's center,
                even when a station name wraps and changes the height of the row. */}
            <div aria-hidden="true" className="pointer-events-none">
              {i < data.stops.length - 1 && <div data-timeline-rail className="absolute z-[1] left-[15px] top-[21px] bottom-[-21px] w-[2px] -translate-x-1/2 bg-outline/60">
                <div className="w-full transition-[height] duration-700 ease-linear motion-reduce:transition-none" style={{height:`${segment*100}%`,background:'var(--trip-route)'}}/>
                {progress.kind === 'between' && i === progress.from && <span className="absolute z-20 left-1/2 -translate-x-1/2 -translate-y-1/2 w-2.5 h-3.5 rounded-full bg-surface border-2 transition-[top] duration-700 ease-linear motion-reduce:transition-none shadow-sm"
                  style={{top:`${progress.fraction * 100}%`,borderColor:'var(--trip-route)'}}/>}
              </div>}
              <span data-timeline-stop className={`absolute z-10 left-[15px] top-[21px] -translate-x-1/2 -translate-y-1/2 h-3 w-3 rounded-full border-2 bg-surface ${active || next ? 'ring-4 ring-primary-container' : ''}`}
                style={{borderColor:passed || active || next ? 'var(--trip-route)' : 'rgb(var(--outline-variant))',backgroundColor:passed || active ? 'var(--trip-route)' : undefined}}/>
            </div>
            <div className="min-w-0">
              <div className={`text-[12px] leading-snug break-words ${active || next ? 'font-semibold' : passed ? 'text-on-surface-variant' : 'font-medium'}`}>{stop.name}</div>
              <div className="text-[10px] mt-0.5 text-on-surface-variant">
                {active ? 'DI STASIUN (EST.)' : next ? 'BERIKUTNYA' : passed ? 'TERLEWATI (EST.)' : i === 0 ? 'ASAL' : i === data.stops.length-1 ? 'TUJUAN' : `Stasiun ${i+1}`}
              </div>
            </div>
            <div className="text-right min-w-[76px]">
              <div className="text-[12px] font-semibold"><Clock seconds={stop.source_seconds}/></div>
              {stop.estimated_arrival_seconds != null && <div className="text-[10px] text-on-surface-variant mt-0.5 whitespace-nowrap">~<Clock seconds={stop.estimated_arrival_seconds}/></div>}
            </div>
          </li>;
        })}
      </ol>
      <div className="rounded-lg bg-surface-container/65 px-2.5 py-2 text-[10px] leading-relaxed text-on-surface-variant">
        <strong className="block text-on-surface mb-0.5">Snapshot KCI {data.capture_date}</strong>
        Waktu tebal dari sumber; ~ perkiraan tiba. Snapshot parsial, tanggal layanan belum terverifikasi. Bukan GPS langsung.
      </div>
    </>}
  </section>;
}

'use client';

import { useEffect, useRef, useState, type CSSProperties } from 'react';
import type { VehicleState } from '@/types/transit';
import { railPrediction, timelineEta, tripProgress, type TripPosition } from '@/lib/kciTimeline';
import { API_BASE } from '@/lib/env';

import { parseRailItinerary, type RailItinerary, type RailOperator } from '@/lib/railSchedule';

type Loading = { kind: 'loading' } | { kind: 'failed' } | { kind: 'ready'; data: RailItinerary };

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

export function KciTripSchedule({ vehicleId, sample, position, routeColor, operator = 'kci' }: {
  vehicleId: string; sample?: VehicleState; position?: TripPosition; routeColor?: string; operator?: RailOperator;
}) {
  const [state, setState] = useState<Loading>({ kind: 'loading' });
  const [attempt, setAttempt] = useState(0);
  const listRef = useRef<HTMLOListElement>(null);
  const focusRef = useRef<HTMLLIElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: 'loading' });
    fetch(`${API_BASE}/api/${operator}/trip?vehicle_id=${encodeURIComponent(vehicleId)}`, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error('Itinerary unavailable');
        const data = parseRailItinerary(await response.json(), operator);
        if (!data || data.vehicle_id !== vehicleId) throw new Error('Wrong itinerary');
        if (!controller.signal.aborted) setState({ kind: 'ready', data });
      })
      .catch(() => { if (!controller.signal.aborted) setState({ kind: 'failed' }); });
    return () => controller.abort();
  }, [vehicleId, attempt, operator]);

  const data = state.kind === 'ready' ? state.data : null;
  const progress = tripProgress(data?.stops ?? [], position);
  const [now,setNow]=useState(()=>Date.now());
  useEffect(()=>{
    if(!sample?.updated_at) return;
    setNow(Date.now());
    const timer=window.setInterval(()=>setNow(Date.now()),1000);
    return ()=>window.clearInterval(timer);
  },[sample?.updated_at]);
  const prediction=data && (data.officialKci || operator==='kci')
    ? railPrediction(vehicleId,data.stops,progress,sample,now) : null;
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
  return <section aria-label={operator === 'kci' ? "Rincian jadwal KCI" : operator === 'gapeka' ? "Rincian GAPEKA" : "Rincian jadwal LRT Jakarta"} style={routeStyle} className="min-w-0 text-xs space-y-3">
    {state.kind === 'loading' && <p role="status" className="rounded-xl p-3 bg-surface-container">Memuat jadwal kereta...</p>}
    {state.kind === 'failed' && <p role="status" className="rounded-xl p-3 bg-surface-container">Jadwal belum tersedia. <button type="button" className="underline text-primary" onClick={() => setAttempt(n => n + 1)}>Coba lagi</button></p>}
    {data && <>
      {data.previousTrain && <p>Sambungan dari KA {data.previousTrain}</p>}
      {data.continuesAs && <p>Lanjut sebagai KA {data.continuesAs}</p>}
      <div className="rounded-xl border border-outline bg-surface-container/40 px-3 py-3">
        <div className="flex items-center justify-between gap-2 text-[10px] text-on-surface-variant mb-2">
          <span className="font-semibold uppercase tracking-wider">{data.officialKci?'Jadwal resmi KCI':'Perjalanan'}</span>
          <span className="whitespace-nowrap">WIB</span>
        </div>
        <div className="grid grid-cols-[minmax(0,1fr)_36px_minmax(0,1fr)] items-center gap-2">
          <div className="min-w-0"><span className="text-[10px] text-on-surface-variant">Asal</span><strong className="block text-sm leading-tight break-words">{data.origin}</strong><span className="block mt-1"><Clock seconds={data.stops[0].primary_seconds} /></span></div>
          <div aria-hidden="true" className="flex items-center gap-1"><span className="h-2 w-2 rounded-full shrink-0 border-2" style={{borderColor:'var(--trip-route)'}}/><span className="h-px flex-1 bg-outline"/><span className="h-2 w-2 rounded-full shrink-0" style={{background:'var(--trip-route)'}}/></div>
          <div className="text-right min-w-0"><span className="text-[10px] text-on-surface-variant">Tujuan</span><strong className="block text-sm leading-tight break-words">{data.destination}</strong><span className="block mt-1"><Clock seconds={data.stops[data.stops.length - 1].primary_seconds} /></span></div>
        </div>
        {progress.kind !== 'unknown' && progressIndex !== null && <div className="border-t border-outline/70 pt-3 mt-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold min-w-0">{progress.kind === 'at-stop' ? `Di ${data.stops[progress.index].name}` : `Menuju ${data.stops[progress.to].name}`}</span>
            <span className="shrink-0 text-[10px] font-mono text-on-surface-variant">{Math.floor(progressIndex) + 1}/{data.stops.length}</span>
          </div>
          {prediction && <div className="arrival-summary">
            <div>Prediksi tiba · {prediction.station}</div>
            <strong><Clock seconds={prediction.seconds}/> WIB</strong>
            <span>{prediction.remaining<60 ? '<1 mnt' : Math.ceil(prediction.remaining/60)+' mnt'}</span>
          </div>}
          {progress.kind==='at-stop' && progress.index===data.stops.length-1 &&
            <div className="text-on-surface-variant">Tiba di stasiun tujuan</div>}
          <div aria-label="Kemajuan estimasi perjalanan" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(100*progressIndex/(data.stops.length-1))} className="h-1.5 overflow-hidden rounded-full bg-outline/50">
            <div className="h-full rounded-full transition-[width] duration-700 ease-linear motion-reduce:transition-none" style={{width:`${100*progressIndex/(data.stops.length-1)}%`,background:'var(--trip-route)'}}/>
          </div>
        </div>}
      </div>
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold text-on-surface">{data.stops.length} stasiun</h3>
        {focusIndex >= 0 && <button type="button" onClick={goToPosition} className="text-[10px] text-primary font-semibold px-2 py-1.5 rounded-lg border border-outline hover:bg-primary-container shrink-0">Lihat posisi</button>}
      </div>
      <ol ref={listRef} aria-label="Jadwal perjalanan per stasiun" className="max-h-[300px] overflow-y-auto custom-scroll rounded-xl border border-outline/70 px-2 py-1">
        {data.stops.map((stop, i) => {
          const modeled = stop.arrival_kind === 'estimated' ? stop.arrival_seconds : null;
          const eta = timelineEta(prediction, i, modeled, sample?.delay_sec);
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
              {passed && <span className="sr-only">Terlewati (estimasi)</span>}
              {(active || next || (!passed && (i === 0 || i === data.stops.length-1))) && <div className="text-[10px] mt-0.5 text-on-surface-variant uppercase">
                {active ? 'Di stasiun' : next ? 'Berikutnya' : i === 0 ? 'Asal' : 'Tujuan'}
              </div>}
            </div>
            <div className="text-right min-w-[76px]">
              <div className="text-[12px] font-semibold">{stop.primary_estimated ? "~" : ""}<Clock seconds={stop.primary_seconds}/></div>
              {active && i === 0 && stop.ready_seconds != null && prediction && now < Date.parse(vehicleId.split(':')[0]+'T00:00:00+07:00') + stop.primary_seconds*1000 && <div className="text-[10px] text-on-surface-variant">Estimasi siap sejak {serviceTime(stop.ready_seconds).slice(0,5)}</div>}
              {eta != null && <div aria-label={`Prediksi tiba ${serviceTime(eta)} WIB`} className="text-[10px] font-normal tabular-nums text-on-surface-variant mt-0.5 whitespace-nowrap">
                Tiba {serviceTime(eta).replace(/:(\d{2}):00(?= |$)/, '.$1')}
              </div>}
              {stop.arrival_seconds != null && (stop.arrival_kind === 'official' || (eta == null && !passed && !active && !data.officialKci && operator !== 'kci')) && <div className="text-[10px] text-on-surface-variant mt-0.5 whitespace-nowrap">{stop.arrival_kind === 'estimated' ? '~' : 'Tiba resmi '}<Clock seconds={stop.arrival_seconds}/></div>}
            </div>
          </li>;
        })}
      </ol>
      <details className="rounded-lg bg-surface-container/65 px-2.5 py-2 text-[10px] leading-relaxed text-on-surface-variant">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 [&::-webkit-details-marker]:hidden">
          <span className="min-w-0">
            <strong className="block text-on-surface mb-0.5">{data.officialKci ? 'Jadwal resmi KCI' : operator === 'kci' ? 'KCI' : operator === 'gapeka' ? 'GAPEKA 2026' : 'LRT Jakarta'}</strong>
            <span>{data.officialKci ? "Estimasi berdasarkan jadwal resmi" : operator === "gapeka" ? "Jadwal rencana dari DJKA." : "Data jadwal bersumber dari operator."}</span>
          </span>
          <span aria-hidden="true" className="shrink-0 text-sm">ⓘ</span>
        </summary>
        <div className="mt-2 border-t border-outline/60 pt-2">
          <p>{data.officialKci ? "Jam sesuai tabel KCI. Posisi kereta merupakan estimasi." : operator === "gapeka" ? "Fallback saat snapshot harian belum tersedia. Hari libur dan KA tambahan tidak dikonfirmasi." : `Data diambil ${data.capture_date}. Cakupan parsial; hari layanan belum dipastikan.`}</p>
          <p>{data.officialKci ? 'Jam tebal menunjukkan keberangkatan atau kedatangan di tujuan. Tiba menunjukkan prediksi model (WIB). Model memperkirakan waktu berhenti sesuai jarak dan waktu antarstasiun. Perkiraan siap di asal berkeyakinan rendah dan tidak memastikan ketersediaan naik.' : operator === 'kci' ? 'Jam tebal menunjukkan jadwal resmi. Tiba menunjukkan prediksi model (WIB).' : operator === 'gapeka' ? 'Jam tebal: berangkat (tiba di tujuan). ~: jam perkiraan, tidak tercetak di GAPEKA.' : 'Jam tebal: berangkat (tiba di tujuan). Jam kecil: tiba.'} Posisi bukan dari GPS langsung.</p>
        </div>
      </details>
    </>}
  </section>;
}

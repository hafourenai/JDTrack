'use client';

import { useEffect, useRef, useState } from 'react';
import { API_BASE } from '@/lib/env';
import type { StopItem } from '@/types/transit';
import { KciTripSchedule } from './KciTripSchedule';

const lines = [
  ['bogor', 'Lin Bogor'], ['cikarang', 'Lin Cikarang'],
  ['rangkasbitung', 'Lin Rangkasbitung'], ['tangerang', 'Lin Tangerang'], ['tanjungpriuk', 'Lin Tanjung Priok'],
] as const;
type Day = 'weekday' | 'saturday' | 'sunday';
type Row = { time: string; service_seconds: number; train_id: string; dest: string; route: string; time_estimated?: boolean; vehicle_id?: string };
type Schedule = {
  openkrl_station_id: string | null;
  available_day_types: Day[];
  metadata: { captures: Record<Day, string | null>; source?: 'kci_snapshot' | 'gapeka_planned' | 'unavailable'; capture_date?: string; partial?: boolean; station_observed?: boolean };
  departures: Record<Day, Row[]>;
};
const dayLabels: Record<Day, string> = { weekday: 'Hari Kerja', saturday: 'Sabtu', sunday: 'Minggu' };

function Departures({ line, station }: { line: string; station: string }) {
  const [data, setData] = useState<Schedule | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [chosen, setChosen] = useState<Day | ''>('');
  const [selectedTrip, setSelectedTrip] = useState<string | null>(null);
  const nextRow = useRef<HTMLTableRowElement>(null);
  const dateWib = new Date(Date.now() + 7 * 3600000).toISOString().slice(0, 10);
  const weekday = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'Asia/Jakarta' }).format(new Date());
  const today: Day = weekday === 'Sat' ? 'saturday' : weekday === 'Sun' ? 'sunday' : 'weekday';
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setFailed(false);
    fetch(`${API_BASE}/api/openkrl/${encodeURIComponent(line)}/${encodeURIComponent(station)}?service_date=${dateWib}`, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error();
        const value = await response.json() as Schedule;
        if (!value.departures || !Array.isArray(value.available_day_types)) throw new Error();
        if (!controller.signal.aborted) setData(value);
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [line, station, attempt, dateWib]);
  useEffect(() => {
    nextRow.current?.scrollIntoView({ block: 'nearest' });
  }, [data, chosen, today]);
  if (failed) return <p role="status">Jadwal Open-KRL belum dapat dimuat. <button type="button"
    className="text-primary underline" onClick={() => setAttempt(n => n + 1)}>Coba lagi</button></p>;
  if (!data) return <p role="status">Memuat jadwal…</p>;
  if (data.metadata.source === 'unavailable') return <p role="status">Jadwal lintas ini belum terverifikasi dan tidak ditampilkan. Rute tetap tersedia di peta.</p>;
  if (data.metadata.source === 'kci_snapshot' || data.metadata.source === 'gapeka_planned') {
    const planned = data.metadata.source === 'gapeka_planned';
    const rows = data.available_day_types.flatMap(day => data.departures[day] ?? []);
    return <div className="space-y-2">
      <p className="rounded bg-warning-container px-2 py-1 text-on-warning-container">{planned ? "GAPEKA 2026: jadwal rencana, layanan hari ini belum terkonfirmasi. ~: perkiraan waktu." : `Snapshot KCI ${data.metadata.capture_date}: cakupan parsial, tanggal layanan belum terverifikasi. Bukan jadwal live.`}</p>
      {!planned && !data.metadata.station_observed ? <p role="status">Stasiun ini belum tercakup dalam snapshot KCI.</p> : rows.length ?
        <div className="max-h-48 overflow-auto"><table className="w-full text-left tabular-nums">
          <caption className="sr-only">Jadwal kereta (WIB)</caption>
          <thead><tr><th>Waktu (WIB)</th><th>KA</th><th>Tujuan</th></tr></thead>
          <tbody>{rows.map(row => <tr key={[row.train_id, row.service_seconds, row.dest].join('/')}><td>{row.time_estimated ? "~" : ""}{row.time}{row.service_seconds >= 86400 ? ' (+1 hari)' : ''}</td><td><button type="button" className="text-primary underline text-left" aria-label={`Rincian KA ${row.train_id}`} onClick={() => setSelectedTrip(row.vehicle_id ?? `${data.metadata.capture_date}:kci:${data.metadata.capture_date}:${row.train_id}`)}>{row.train_id}</button></td><td>{row.dest}</td></tr>)}</tbody>
        </table></div> : <p role="status">Tidak ada keberangkatan tercatat dalam snapshot parsial ini.</p>}
      {selectedTrip && <div className="space-y-1">
        <button type="button" className="text-primary underline" onClick={() => setSelectedTrip(null)}>Tutup rincian KA</button>
        <KciTripSchedule key={selectedTrip} vehicleId={selectedTrip} operator={planned ? "gapeka" : "kci"} />
      </div>}
    </div>;
  }
  if (!data.openkrl_station_id) return <p role="status">Stasiun ini belum tersedia dalam tangkapan Open-KRL.</p>;
  const fallback = data.available_day_types.includes(today) ? today : data.available_day_types[0];
  const day = chosen || fallback;
  const rows = data.departures[day] ?? [];
  const now = new Date(Date.now() + 7 * 3600000);
  const clock = now.getUTCHours() * 3600 + now.getUTCMinutes() * 60 + now.getUTCSeconds();
  const serviceClock = clock < 12600 ? clock + 86400 : clock;
  const next = day === today ? rows.findIndex(row => row.service_seconds >= serviceClock) : -1;
  return <div className="space-y-2">
    {today !== day && <p role="status" className="rounded bg-surface px-2 py-1 text-on-surface-variant">
      Tangkapan {dayLabels[today]} belum tersedia. Menampilkan {dayLabels[day]} sebagai jadwal statis, bukan layanan hari ini.
    </p>}
    <label className="block">Tipe hari layanan
      <select className="block w-full rounded bg-surface p-2" value={day} onChange={e => setChosen(e.target.value as Day)}>
        {(['weekday', 'saturday', 'sunday'] as Day[]).map(value =>
          <option key={value} value={value} disabled={!data.available_day_types.includes(value)}>
            {dayLabels[value]}{data.available_day_types.includes(value) ? '' : ' · belum tersedia'}
          </option>)}
      </select>
    </label>
    <p className="text-on-surface-variant">Tangkapan {dayLabels[day]}: {data.metadata.captures[day] ?? 'belum tersedia'}.</p>
    {rows.length ? <div className="max-h-48 overflow-auto">
      <table className="w-full text-left tabular-nums">
        <caption className="sr-only">Keberangkatan {dayLabels[day]} WIB</caption>
        <thead><tr><th>Berangkat (WIB)</th><th>KA</th><th>Tujuan</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={[row.train_id, row.time, row.dest].join('/')}
          ref={index === next ? nextRow : undefined}
          className={index === next ? 'bg-primary-container/50' : ''}>
          <td>{row.time}</td><td>{row.train_id}</td><td>{row.dest}</td>
        </tr>)}</tbody>
      </table>
      {next >= 0 && <p className="text-on-surface-variant">Sorotan: patokan jam WIB jadwal statis, bukan waktu langsung.</p>}
    </div> : <p role="status">Tidak ada keberangkatan untuk stasiun dan tipe hari ini.</p>}
  </div>;
}

export function OpenKrlSchedule({ stopsByLine, usesKciSnapshot = false }: { stopsByLine: Record<string, StopItem[]>; usesKciSnapshot?: boolean }) {
  const [open, setOpen] = useState(false);
  const [line, setLine] = useState('bogor');
  const [selected, setSelected] = useState('');
  const stops = stopsByLine[line] ?? [];
  const station = stops.some(stop => stop.stop_id === selected) ? selected : stops[0]?.stop_id;
  if (!Object.values(stopsByLine).some(items => items.length)) return null;
  return <section className="shrink-0 rounded-xl bg-surface-container border border-outline p-3 text-xs">
    <button type="button" aria-expanded={open} className="w-full text-left font-semibold" onClick={() => setOpen(!open)}>
      {usesKciSnapshot ? 'Jadwal KCI / Open-KRL' : 'Jadwal via Open-KRL'}
    </button>
    <p className="mt-1 text-on-surface-variant">Open-KRL · data jadwal CC-BY 4.0; koordinat OSM ODbL. Tidak berafiliasi dengan KAI Commuter.</p>
    <p className="mt-1 text-on-surface-variant">Jadwal statis, bukan GPS langsung atau status keterlambatan. Pengecualian hari libur tidak otomatis berlaku untuk tanggal yang belum ditangkap.</p>
    {usesKciSnapshot && <p className="mt-1 text-on-surface-variant">Snapshot KCI diprioritaskan. GAPEKA menjadi jadwal rencana ketika snapshot hari ini tidak tersedia.</p>}
    {open && <div className="mt-2 space-y-2">
      <label className="block">Lin KRL
        <select className="block w-full rounded bg-surface p-2" value={line} onChange={e => { setLine(e.target.value); setSelected(''); }}>
          {lines.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label className="block">Stasiun keberangkatan
        <select className="block w-full rounded bg-surface p-2" value={station ?? ''} onChange={e => setSelected(e.target.value)}>
          {stops.map(stop => <option key={stop.stop_id} value={stop.stop_id}>{stop.name}</option>)}
        </select>
      </label>
      {station && <Departures key={`${line}/${station}`} line={line} station={station.slice(4)} />}
    </div>}
  </section>;
}

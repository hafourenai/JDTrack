import { useEffect, useState } from 'react';
import { API_BASE } from '@/lib/env';
import type { StopItem } from '@/types/transit';

type Departure = { time: string; train: string; destination: string };
type Days = Record<string, Departure[]>;
const formatDay = new Intl.DateTimeFormat('id-ID', { dateStyle: 'long', timeZone: 'Asia/Jakarta' });
const dateLabel = (day: string) => formatDay.format(new Date(day + 'T12:00:00+07:00'));

function Departures({ station, names }: { station: string; names: Map<string, string> }) {
  const [days, setDays] = useState<Days | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [chosen, setChosen] = useState('');
  const wibNow = Date.now() + 7 * 3600000;
  const today = new Date(wibNow).toISOString().slice(0, 10);
  useEffect(() => {
    const timer = window.setTimeout(() => setAttempt(n => n + 1), 86400000 - wibNow % 86400000);
    return () => window.clearTimeout(timer);
  }, [wibNow]);
  const day = chosen || today;
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    setDays(null);
    fetch(API_BASE + '/api/comuline/bogor/' + encodeURIComponent(station), { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (data.station !== station || !data.days || typeof data.days !== 'object') throw new Error();
        if (!controller.signal.aborted) setDays(data.days);
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [station, attempt]);
  if (failed) return <p role="status">Jadwal Comuline belum dapat dimuat. <button type="button"
    className="text-primary underline" onClick={() => setAttempt(n => n + 1)}>Coba lagi</button></p>;
  if (!days) return <p role="status">Memuat jadwal…</p>;
  const dates = [...new Set([today, ...Object.keys(days)])].sort().reverse();
  return <>
    <label className="block">Tanggal layanan (WIB)
      <select className="block w-full rounded bg-surface p-2" value={day} onChange={e => setChosen(e.target.value)}>
        {dates.map(d => <option key={d} value={d}>{dateLabel(d)}{d < today ? ' · Arsip' : d === today ? ' · Hari ini' : ''}</option>)}
      </select>
    </label>
    {days[day]?.length ? <div className="max-h-48 overflow-auto">
      <table className="w-full text-left tabular-nums">
        <caption className="sr-only">Keberangkatan {dateLabel(day)} WIB</caption>
        <thead><tr><th>Berangkat (WIB)</th><th>KA</th><th>Tujuan</th></tr></thead>
        <tbody>{days[day].map(r => <tr key={[r.time,r.train,r.destination].join('/')}>
          <td>{r.time}</td><td>{r.train}</td><td>{names.get(r.destination) ?? r.destination}</td>
        </tr>)}</tbody>
      </table>
    </div> : <p role="status">Comuline belum menyediakan keberangkatan untuk tanggal ini.</p>}
  </>;
}

export function ComulineSchedule({ stops }: { stops: StopItem[] }) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState('KRL:BOO');
  if (!stops.length) return null;
  const id = stops.some(s => s.stop_id === selected) ? selected : stops[0].stop_id;
  const names = new Map(stops.map(s => [s.stop_id.slice(4), s.name]));
  return <section className="shrink-0 rounded-xl bg-surface-container border border-outline p-3 text-xs">
    <button type="button" aria-expanded={open} className="w-full text-left font-semibold" onClick={() => setOpen(!open)}>
      Jadwal via Comuline · Lin Bogor
    </button>
    {open && <div className="mt-2 space-y-2">
      <label className="block">Stasiun keberangkatan
        <select className="block w-full rounded bg-surface p-2" value={id} onChange={e => setSelected(e.target.value)}>
          {stops.map(s => <option key={s.stop_id} value={s.stop_id}>{s.name}</option>)}
        </select>
      </label>
      <Departures key={id} station={id.slice(4)} names={names} />
    </div>}
  </section>;
}

import { useState } from 'react';
import type { RouteItem, PatternItem, StopItem, TjWindow } from '@/types/transit';

export function servesDay(window: TjWindow, date: string) {
  const compact = date.replaceAll('-', '');
  const index = (new Date(date + 'T00:00:00Z').getUTCDay() + 6) % 7;
  return window.since <= compact && compact <= window.until && Boolean(window.days & (1 << index));
}

export function tjInterval(window: TjWindow) {
  const seconds = window.seconds;
  const spacing = seconds % 60 ? seconds + ' detik' : seconds / 60 + ' menit';
  return window.start + ' – ' + window.end + ' · ' + (window.exact ? 'setiap ' : 'sekitar ') + spacing;
}

export function TjDetails({ route, patterns, stops, focus }: {
  route: RouteItem; patterns: PatternItem[]; stops: Map<string, StopItem>;
  focus: (lon: number, lat: number) => void;
}) {
  const [day, setDay] = useState(() => new Date(Date.now()+7*3600000).toISOString().slice(0,10));
  const info = route.tj;
  if (!info) return null;
  const byId = new Map(patterns.map(p => [p.pattern_id, p]));
  return <section className="rounded-xl border border-outline p-3 space-y-2 text-xs" aria-label={'Rincian ' + route.short_name}>
    <strong>{route.short_name} · {info.category}</strong>
    {!info.catalogued && <p>Kode ini hanya tercantum di GTFS. Periksa rute di kanal operator.</p>}
    {route.short_name === 'JAK.30' && <p>Satu arah tidak ditampilkan karena posisi halte tidak sesuai lintasan.</p>}
    <p>Interval dari halte awal. Jam akhir menandai batas interval. Layanan khusus dan hari libur dapat berubah.</p>
    <label className="block">Tanggal layanan WIB
      <input type="date" value={day} onChange={e => setDay(e.target.value)}
        className="block w-full mt-1 p-2 rounded bg-surface border border-outline" />
    </label>
    {info.variants.map((variant, index) => {
      const path = byId.get(variant.pattern);
      const refs = path?.stops ?? [];
      const windows = variant.windows.filter(w => servesDay(w, day));
      return <div key={variant.pattern} className="border-t border-outline pt-2 space-y-1">
        <strong>{index+1}. {stops.get(refs[0]?.stop_id)?.name} → {variant.destination || stops.get(refs.at(-1)?.stop_id ?? '')?.name}</strong>
        {windows.length ? windows.map(w => <p className="tabular-nums" key={w.start}>{tjInterval(w)}</p>)
          : <p>Tidak ada interval di GTFS untuk tanggal ini.</p>}
        <p>{path?.tj_offsets ? 'Simulasi berdasarkan interval resmi TJ di peta mengikuti waktu sekarang (WIB).' : 'Pola ini hanya tersedia sebagai informasi rute.'}</p>
        <details>
          <summary className="cursor-pointer text-primary py-1">{refs.length} halte</summary>
          <ol>{refs.map(s => {
            const stop = stops.get(s.stop_id);
            return stop && <li key={s.stop_seq}><button type="button" className="text-left py-2 w-full"
              onClick={() => focus(stop.lon,stop.lat)}>{s.stop_seq+1}. {stop.name}
              {s.pickup === false ? ' · turun saja' : s.dropoff === false ? ' · naik saja' : ''}</button></li>;
          })}</ol>
        </details>
      </div>;
    })}
    <p>Diolah dari <a className="underline" href="https://ppid.transjakarta.co.id/informasi/berkala">GTFS Static Transjakarta</a> © 2026 PT Transportasi Jakarta · <a className="underline" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Diambil {route.source_retrieved_at}. Kalender reguler sampai 31 Desember 2028.</p>
  </section>;
}

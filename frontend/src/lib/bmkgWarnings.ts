import type { FillLayerSpecification, LineLayerSpecification } from 'maplibre-gl';

export type Warning = {
  headline: string; description: string; severity: string | null; areas: string[];
  issued: string; effective: string; expires: string; id?: string; event?: string;
  polygons?: GeoJSON.Feature<GeoJSON.Polygon>[];
};
export type Freshness = {
  fetched_at?: string | null; stale?: boolean; partial?: boolean;
  outside_region_count?: number; text_only_count?: number;
  failed_count?: number; skipped_count?: number;
};
export type WarningSnapshot = Freshness & {
  status: string; message?: string; items: Warning[]; features: GeoJSON.Feature[];
};

const escape = (value: unknown) => String(value ?? '').replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
export function warningTime(value?: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—';
  return new Intl.DateTimeFormat('id-ID',{timeZone:'Asia/Jakarta',hour:'2-digit',minute:'2-digit',hour12:false})
    .format(new Date(value)).replace('.',':') + ' WIB';
}
export function warningHTML(p: Record<string, unknown>) {
  let areas = p.areas;
  // MapLibre serializes array properties on queried features.
  if (typeof areas === 'string') { try { areas = JSON.parse(areas); } catch { /* preserve plain text */ } }
  return `<section class="bmkg-warning-popup"><h3>${escape(p.headline)}</h3><p>${escape(p.severity)} · ${escape(Array.isArray(areas) ? areas.join(', ') : areas)}</p>` +
    `<p>${escape(warningTime(String(p.effective ?? '')))} – ${escape(warningTime(String(p.expires ?? '')))}</p>` +
    `<p class="bmkg-warning-description">${escape(p.description)}</p><strong>Sumber: BMKG</strong></section>`;
}
export function warningStatus(data: WarningSnapshot) {
  const notes: string[] = [];
  if (data.status !== 'ok') notes.push('Gagal memuat / refresh peringatan: ' + (data.message || data.status));
  if (data.stale) notes.push('Snapshot terakhir yang masih berlaku; refresh gagal.');
  if (data.partial) notes.push('Data sebagian; detail CAP belum seluruhnya tersedia.');
  if (data.status === 'ok' && !data.stale && !data.partial && !data.items.length)
    notes.push('Tidak ada peringatan dini aktif untuk Jabodetabek.');
  if (data.items.length && !data.features.length) notes.push('Peringatan aktif tanpa area poligon peta (teks-only).');
  if (data.outside_region_count) notes.push(`${data.outside_region_count} area/peringatan di luar cakupan Jabodetabek tidak digambar.`);
  return notes.join(' ');
}
export function activeWarnings(data: WarningSnapshot, now = Date.now()): WarningSnapshot {
  const active = (effective: unknown, expires: unknown) => Date.parse(String(effective)) <= now && now < Date.parse(String(expires));
  return {...data, items:data.items.filter(i=>active(i.effective,i.expires)),
    features:data.features.filter(f=>active(f.properties?.effective,f.properties?.expires))};
}
export function warningLayers(dark: boolean): [FillLayerSpecification, LineLayerSpecification] {
  const color: NonNullable<FillLayerSpecification['paint']>['fill-color'] = ['match',['get','severity'],
    'Extreme',dark?'#F1A3A5':'#7F1D1D','Severe',dark?'#E9A275':'#A34418',
    'Moderate',dark?'#DFC777':'#8A650D','Minor',dark?'#A1BAD8':'#42658C',dark?'#B2BAC5':'#596579'];
  return [
    {id:'jd-bmkg-cap-fill',type:'fill',source:'jd-bmkg-cap',paint:{'fill-color':color,'fill-opacity':dark?.17:.13}},
    {id:'jd-bmkg-cap-line',type:'line',source:'jd-bmkg-cap',paint:{'line-color':color,'line-width':2.5,'line-opacity':.9}},
  ];
}
export function warningBounds(features: GeoJSON.Feature[]): [[number,number],[number,number]] | null {
  let west=Infinity, south=Infinity, east=-Infinity, north=-Infinity;
  for (const f of features) if (f.geometry.type === 'Polygon') for (const ring of f.geometry.coordinates)
    for (const [x,y] of ring) if (Number.isFinite(x) && Number.isFinite(y)) {
      west=Math.min(west,x);east=Math.max(east,x);south=Math.min(south,y);north=Math.max(north,y);
    }
  return west === Infinity ? null : [[west,south],[east,north]];
}
export function warningPadding(width: number, height: number) {
  return width >= 1024 ? {top:90,right:70,bottom:90,left:440} :
    {top:80,right:30,bottom:Math.min(Math.round(height*.48),390),left:30};
}

export const WARNING_POLL_MS = 180000;
export function pollWarnings(load: (signal: AbortSignal) => Promise<void>, visibility = document,
  timers: Pick<typeof window,'setTimeout'|'clearTimeout'> = window, clock = Date.now) {
  let disposed=false, running=false, last=-Infinity, timer: number | undefined;
  let controller: AbortController | undefined;
  function schedule() {
    timers.clearTimeout(timer);
    if (!disposed && !visibility.hidden && !running)
      timer=timers.setTimeout(run,Math.max(0,WARNING_POLL_MS-(clock()-last)));
  }
  async function run() {
    if (disposed || visibility.hidden || running) return;
    running=true; last=clock();controller=new AbortController();
    try { await load(controller.signal); } finally { running=false;schedule(); }
  }
  function visible() {
    if (visibility.hidden) { timers.clearTimeout(timer);controller?.abort(); }
    else schedule();
  }
  visibility.addEventListener('visibilitychange',visible);
  schedule();
  return () => { disposed=true;timers.clearTimeout(timer);controller?.abort();visibility.removeEventListener('visibilitychange',visible); };
}

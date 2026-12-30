'use client';

import { useEffect, useMemo, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { activeWarnings, pollWarnings, warningStatus, type Warning, type Freshness } from '@/lib/bmkgWarnings';
import { points, feedError } from '@/lib/hazards';
import { API_BASE } from '@/lib/env';

export type Forecast = {
  lat?: number | null; lon?: number | null;
  code: string; village: string | null; city: string | null; condition: string | null;
  temperature: number | null; humidity: number | null; wind: number | null;
  direction: string | null; issued: string | null; valid: string;
};
export type { Warning } from '@/lib/bmkgWarnings';
export type Snapshot<T> = Freshness & {
  status: string; message: string; items: T[]; features: GeoJSON.Feature[];
};

export function useBmkg<K extends 'weather' | 'warnings'>(
  mapRef: MutableRefObject<MapLibreMap | null>, kind: K
) {
  type Item = K extends 'weather' ? Forecast : Warning;
  const [enabled, setEnabled] = useState(false);
  const [snapshot, setSnapshot] = useState<Snapshot<Item> | null>(null);
  const [instant, setInstant] = useState(Date.now);
  useEffect(() => {
    if (!enabled) return;
    const load = async (signal: AbortSignal) => {
      try {
        const res = await fetch(API_BASE + '/api/osint/bmkg/' + kind, {signal,cache:'no-store'});
        if (!res.ok) throw new Error();
        const data: Snapshot<Item> = await res.json();
        if (signal.aborted) return;
        if (!Array.isArray(data.items) || !Array.isArray(data.features)) throw new Error();
        setSnapshot(previous => data.status !== 'ok' && previous ?
          {...previous,status:data.status,message:data.message,stale:true} : data);
        setInstant(Date.now());
      } catch {
        if (!signal.aborted) setSnapshot(previous => ({
          ...(previous || {items:[],features:[]}), status:'unavailable',
          message:'Gagal memuat / refresh peringatan', stale:!!previous,
        }));
      }
    };
    const controller = new AbortController();
    const stop = kind === 'warnings' ? pollWarnings(load) : (void load(controller.signal), () => controller.abort());
    return () => { stop();setSnapshot(null); };
  }, [enabled, kind]);

  const data = useMemo(() => kind === 'warnings' && snapshot ?
    activeWarnings(snapshot as Snapshot<Warning>, instant) : snapshot, [kind,snapshot,instant]);
  // Schedule only the next local validity boundary, retaining fetched_at unchanged.
  useEffect(() => {
    if (!enabled || kind !== 'warnings' || !snapshot) return;
    const dates = (snapshot.items as Warning[]).flatMap(i=>[Date.parse(i.effective),Date.parse(i.expires)])
      .filter(t=>Number.isFinite(t) && t > Date.now());
    if (!dates.length) return;
    const timer = window.setTimeout(()=>setInstant(Date.now()),Math.min(Math.min(...dates)-Date.now()+1,2147483647));
    return () => window.clearTimeout(timer);
  }, [enabled,kind,snapshot,instant]);

  const items = (data?.items ?? []) as Item[];
  const features = useMemo(()=>points(data?.features ?? []),[data]);
  let status = !data ? 'Memuat…' : kind === 'warnings' ? warningStatus(data as Snapshot<Warning>) :
    data.status !== 'ok' ? feedError(data.status) : !items.length ? 'Prakiraan tidak tersedia' : '';
  if (kind === 'weather' && data?.status === 'ok') {
    const missing = (items as Forecast[]).filter(i=>!features.some(f=>f.properties?.code === i.code));
    if (missing.length) status='Tanpa koordinat valid: ' + missing.map(i=>i.code).join(', ');
  }
  const polygons = useMemo(()=>(data?.features ?? []).filter((f): f is GeoJSON.Feature<GeoJSON.Polygon> => f.geometry.type === 'Polygon'),[data]);
  return {enabled,setEnabled,items,status,features,polygons,snapshot:data};
}

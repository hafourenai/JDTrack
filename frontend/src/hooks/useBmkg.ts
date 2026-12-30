'use client';

import { useEffect, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { points, feedError } from '@/lib/hazards';
import { API_BASE } from '@/lib/env';

export type Forecast = {
  lat?: number | null; lon?: number | null;
  code: string; village: string | null; city: string | null; condition: string | null;
  temperature: number | null; humidity: number | null; wind: number | null;
  direction: string | null; issued: string | null; valid: string;
};
export type Warning = {
  headline: string; description: string; severity: string | null; areas: string[];
  issued: string; effective: string; expires: string;
};
type Snapshot<T> = {
  status: string; message: string; items: T[];
  features: GeoJSON.Feature[];
};

export function useBmkg<K extends 'weather' | 'warnings'>(
  mapRef: MutableRefObject<MapLibreMap | null>, kind: K
) {
  type Item = K extends 'weather' ? Forecast : Warning;
  const [enabled, setEnabled] = useState(false);
  const [features, setFeatures] = useState<GeoJSON.Feature<GeoJSON.Point>[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [status, setStatus] = useState('Memuat…');

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const map = mapRef.current;
    const id = 'jd-bmkg-cap';
    let timer: number | undefined;
    let polygons: GeoJSON.Feature<GeoJSON.Polygon>[] = [];

    function remove() {
      if (!mapRef.current || !map) return;
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    }

    function attach() {
      if (!map || !polygons.length || !map.getLayer('traffic-corridors-line') || map.getSource(id)) return;
      map.addSource(id, { type: 'geojson', data: { type: 'FeatureCollection', features: polygons } });
      map.addLayer({ id, type: 'fill', source: id, paint: {
        'fill-color': '#f97316', 'fill-opacity': 0.22, 'fill-outline-color': '#c2410c',
      } }, 'traffic-corridors-line');
    }

    // A one-shot expiry removes old CAP areas locally. It never polls the network.
    function show(data: Snapshot<Item>) {
      if (kind === 'weather') {
        setItems(data.items);
        const valid = points(data.features);
        setFeatures(valid);
        const missing = data.items.filter(item => 'code' in item && !valid.some(f => f.properties?.code === item.code));
        setStatus(!data.items.length ? 'Prakiraan tidak tersedia' : missing.length ?
          'Tanpa koordinat valid: ' + missing.map(item => (item as Forecast).code).join(', ') : '');
        return;
      }
      const now = Date.now();
      const active = data.items.filter(item => 'expires' in item && Date.parse(item.expires) > now);
      setItems(active);
      setStatus(active.length ? '' : 'Tidak ada peringatan aktif');
      remove();
      polygons = data.features.filter((f): f is GeoJSON.Feature<GeoJSON.Polygon> => f.geometry.type === 'Polygon' && Date.parse(f.properties?.expires) > now);
      attach();
      if (active.length) {
        const next = Math.min(...active.map(item => Date.parse((item as Warning).expires)));
        timer = window.setTimeout(() => show(data), Math.min(next - now + 1, 2147483647));
      }
    }

    async function load() {
      try {
        const res = await fetch(API_BASE + '/api/osint/bmkg/' + kind, { signal: controller.signal, cache: 'no-store' });
        if (!res.ok) throw new Error();
        const data: Snapshot<Item> = await res.json();
        if (controller.signal.aborted) return;
        if (data.status !== 'ok') {
          setStatus(feedError(data.status));
          return;
        }
        if (!Array.isArray(data.items) || !Array.isArray(data.features)) throw new Error();
        if (kind === 'warnings') map?.on('style.load', attach);
        show(data);
      } catch {
        if (!controller.signal.aborted) setStatus('Tidak tersedia');
      }
    }
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      if (kind === 'warnings') {
        map?.off('style.load', attach);
        remove();
      }
      setItems([]);
      setFeatures([]);
      setStatus('Memuat…');
    };
  }, [enabled, kind, mapRef]);

  return { enabled, setEnabled, items, status, features };
}

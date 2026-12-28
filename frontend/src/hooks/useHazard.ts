'use client';

import { useEffect, useState, type MutableRefObject } from 'react';
import { Popup, type Map as MapLibreMap, type MapMouseEvent } from 'maplibre-gl';
import { API_BASE } from '@/lib/env';
import { details, paints, wib, type Hazard, type Snapshot } from '@/lib/hazards';

export function useHazard(mapRef: MutableRefObject<MapLibreMap | null>, kind: Hazard) {
  const [enabled, setEnabled] = useState(false);
  const [status, setStatus] = useState('Memuat…');

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !enabled) return;
    const controller = new AbortController();
    const id = 'jd-' + kind;
    let data: Snapshot | undefined;
    let popup: Popup | undefined;

    function attach() {
      if (!map || !data?.features.length || !map.getLayer('stops-rail') || map.getSource(id)) return;
      map.addSource(id, { type: 'geojson', data: { type: 'FeatureCollection', features: data.features } });
      map.addLayer({ id, type: 'circle', source: id, paint: paints[kind] }, 'stops-rail');
    }

    function click(e: MapMouseEvent) {
      if (!map?.getLayer(id) || !data) return;
      const layers = [id, 'buses-dot', 'trains-body', 'trains-casing', 'trains-label',
        'cctv-clusters', 'cctv-points', 'stops-rail'].filter(layer => map.getLayer(layer));
      const [hit] = map.queryRenderedFeatures(e.point, { layers });
      if (hit?.layer.id !== id) return;
      popup?.remove();
      popup = new Popup({ className: 'hazard-popup', maxWidth: '240px' })
        .setLngLat(e.lngLat).setText(details(kind, data.source, hit.properties)).addTo(map);
    }

    setStatus('Memuat…');
    const load = async () => {
      try {
        const res = await fetch(API_BASE + '/api/osint/' + kind, { signal: controller.signal, cache: 'no-store' });
        if (!res.ok) throw new Error();
        const result: Snapshot = await res.json();
        if (controller.signal.aborted) return;
        if (result.status !== 'ok') {
          setStatus(result.status === 'disabled' ? 'Feed dinonaktifkan' :
            result.status === 'unconfigured' ? 'Feed belum dikonfigurasi' : 'Tidak tersedia');
          return;
        }
        if (!Array.isArray(result.features)) throw new Error();
        data = result;
        setStatus(result.features.length + ' titik · ' + result.source + ' · ' + wib(result.fetched_at));
        if (data.features.length) {
          map.on('style.load', attach);
          map.on('click', click);
          attach();
        }
      } catch {
        if (!controller.signal.aborted) setStatus('Tidak tersedia');
      }
    };
    void load();
    return () => {
      controller.abort();
      popup?.remove();
      map.off('style.load', attach);
      map.off('click', click);
      if (mapRef.current && map.getLayer(id)) map.removeLayer(id);
      if (mapRef.current && map.getSource(id)) map.removeSource(id);
    };
  }, [enabled, kind, mapRef]);

  return { enabled, setEnabled, status };
}

'use client';

import { useEffect, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { SlidersHorizontal, X } from 'lucide-react';
import { useHazard } from '@/hooks/useHazard';
import type { Mode } from '@/lib/hazards';

type Props = { mapRef: MutableRefObject<MapLibreMap | null> };

export function MapTools({ mapRef }: Props) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<Mode>('Normal');
  const earthquakes = useHazard(mapRef, 'earthquakes');
  const wildfires = useHazard(mapRef, 'wildfires');

  useEffect(() => {
    const container = mapRef.current?.getCanvasContainer();
    if (!container || mode === 'Normal') return;
    container.dataset.optic = mode;
    return () => { delete container.dataset.optic; };
  }, [mode, mapRef]);

  return (
    <>
      <button type="button" title="Lapisan & filter" aria-label="Lapisan & filter" aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="grid place-items-center w-8 h-8 rounded-lg hover:bg-surface-container aria-expanded:bg-secondary-container">
        <SlidersHorizontal className="w-4 h-4" />
      </button>
      {mode !== 'Normal' && (
        <span className="absolute bottom-full mb-2 right-0 rounded-lg bg-surface px-2 py-1 border border-outline text-[11px] whitespace-nowrap pointer-events-none">
          <b>{mode}</b> · Filter visual tanpa sensor
        </span>
      )}
      {open && (
        <section aria-label="Pengaturan peta" onKeyDown={e => { if (e.key === 'Escape') setOpen(false); }}
          className="absolute right-12 bottom-0 z-10 w-[min(280px,calc(100vw-72px))] max-h-[calc(100dvh-160px)] overflow-auto rounded-2xl p-3 border border-outline bg-surface shadow-sm text-xs space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="font-semibold text-sm">Lapisan & filter</h2>
            <button type="button" aria-label="Tutup pengaturan" onClick={() => setOpen(false)}><X size={16} /></button>
          </div>
          {([['Gempa', earthquakes], ['Karhutla / Hotspot', wildfires]] as const).map(([label, layer]) => (
            <div key={label}>
              <label className="flex items-center gap-2 cursor-pointer font-medium">
                <input type="checkbox" checked={layer.enabled} onChange={e => layer.setEnabled(e.target.checked)} />
                {label}
              </label>
              {layer.enabled && <p role="status" className="mt-1 pl-5 text-on-surface-variant text-[11px]">{layer.status}</p>}
            </div>
          ))}
          <div role="group" aria-label="Filter visual" className="grid grid-cols-4 p-1 rounded-xl bg-surface-container">
            {(['Normal', 'FLIR', 'NVG', 'CRT'] as const).map(value => (
              <button type="button" key={value} aria-pressed={value === mode} onClick={() => setMode(value)}
                className="py-2 rounded-lg font-medium aria-pressed:bg-surface aria-pressed:text-secondary aria-pressed:shadow-sm">
                {value}
              </button>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

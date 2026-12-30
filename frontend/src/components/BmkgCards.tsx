import { memo } from 'react';
import type { Forecast, Warning } from '@/hooks/useBmkg';
import { wib, wind } from '@/lib/hazards';

function measured(value: number | null, unit: string) {
  return value == null ? '—' : value + unit;
}

export const BmkgCards = memo(function BmkgCards({ items, onFocus }: {
  items: (Forecast | Warning)[]; onFocus?: (features: GeoJSON.Feature[]) => void;
}) {
  return (
    <div className="space-y-2 mt-2 text-xs leading-5">
      {items.map((item, index) => (
        <article key={'code' in item ? item.code : item.issued + index}
          className="p-3 border border-outline bg-surface rounded-lg text-on-surface-variant">
          {'code' in item ? (
            <>
              <h3 className="font-headline text-sm font-bold text-on-surface">{item.village || item.code}</h3>
              {item.city && <p>{item.city}</p>}
              <div className="flex gap-2 items-center justify-between my-2">
                <strong className="text-2xl text-on-surface">{measured(item.temperature, ' °C')}</strong>
                <span className="bg-secondary-container text-on-secondary-container rounded-md px-2 py-1">{item.condition || '—'}</span>
              </div>
              <p>Kelembapan <b>{measured(item.humidity, '%')}</b></p>
              <p>Angin <b>{measured(item.wind, ' km/jam')}</b> {wind(item.direction).label}</p>
              <p className="mt-2 pt-2 border-t border-outline">Berlaku {wib(item.valid)}</p>
            </>
          ) : (
            <>
              <b className="text-on-surface">{item.headline}</b>
              <p>{item.severity || '—'} · {item.areas.join(', ')}</p>
              <p>Mulai {wib(item.effective)}</p>
              <p>Berakhir {wib(item.expires)}</p>
              {item.polygons?.length ? <button type="button" className="my-2 underline text-primary"
                onClick={()=>onFocus?.(item.polygons!)}>Lihat area peringatan</button> :
                <p>Tanpa area poligon peta (teks-only).</p>}
              {item.description && <details><summary className="cursor-pointer underline">Wilayah & rincian</summary>
                <p className="whitespace-pre-line">{item.description}</p>
              </details>}
            </>
          )}
          <p>Terbit {wib(item.issued)}</p>
          <strong>Sumber: BMKG</strong>
        </article>
      ))}
    </div>
  );
});

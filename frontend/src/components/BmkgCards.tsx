import { memo } from 'react';
import type { Forecast, Warning } from '@/hooks/useBmkg';
import { wib, wind } from '@/lib/hazards';

function measured(value: number | null, unit: string) {
  return value == null ? '—' : value + unit;
}

export const BmkgCards = memo(function BmkgCards({ items }: { items: (Forecast | Warning)[] }) {
  return (
    <div className="space-y-2 mt-2 text-[11px] leading-4">
      {items.map((item, index) => (
        <article key={'code' in item ? item.code : item.issued + index}
          className="p-2.5 bg-surface-container rounded-lg text-on-surface-variant">
          {'code' in item ? (
            <>
              <b className="text-on-surface">{item.village || item.code} · {item.city}</b>
              <p>{item.condition || '—'} · {measured(item.temperature, ' °C')} · RH {measured(item.humidity, '%')}</p>
              <p>Angin {wind(item.direction).label} {measured(item.wind, ' km/jam')}</p>
              <p>Berlaku {wib(item.valid)}</p>
            </>
          ) : (
            <>
              <b className="text-on-surface">{item.headline}</b>
              <p>{item.severity || '—'} · {item.areas.join(', ')}</p>
              <p>Mulai {wib(item.effective)}</p>
              <p>Berakhir {wib(item.expires)}</p>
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

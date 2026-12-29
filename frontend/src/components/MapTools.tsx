'use client';

import { useEffect, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { Mic, SlidersHorizontal, X } from 'lucide-react';
import { useBmkg } from '@/hooks/useBmkg';
import { BmkgCards } from './BmkgCards';
import { useHazard } from '@/hooks/useHazard';
import { useForecastLayer } from '@/hooks/useForecastLayer';
import { metrics, preset, wib, type Metric, type Mode } from '@/lib/hazards';
import { useVoiceCommands } from '@/hooks/useVoiceCommands';
import { API_BASE } from '@/lib/env';
import { report } from '@/lib/briefing';
import { places, type Counts, type Command } from '@/lib/voice';
import type { ThemePreference } from '@/types/transit';

type Props = {
  counts?: Counts;
  mapRef: MutableRefObject<MapLibreMap | null>;
  theme: (value: ThemePreference) => void;
  traffic: (value: boolean) => void;
  breakFollow: () => void;
};

export function MapTools({ counts, mapRef, theme, traffic, breakFollow }: Props) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<Mode>('Normal');
  const earthquakes = useHazard(mapRef, 'earthquakes');
  const wildfires = useHazard(mapRef, 'wildfires');

  const bmkg = useHazard(mapRef, 'bmkg');
  const weather = useBmkg(mapRef, 'weather');
  const warnings = useBmkg(mapRef, 'warnings');

  const [metric, setMetric] = useState<Metric>('off');
  useForecastLayer(mapRef, metric, weather.features);
  function chooseMetric(value: Metric) {
    setMetric(value);
    weather.setEnabled(value !== 'off');
  }
  function applyMode(value: Mode) {
    const config = preset(value);
    setMode(value);
    chooseMetric(config.metric);
    wildfires.setEnabled(config.fire);
    warnings.setEnabled(config.alerts);
    earthquakes.setEnabled(config.quakes);
    bmkg.setEnabled(config.quakes);
  }
  const legend = [
    weather.enabled && (metric === 'temperature' ? '°C · biru <26 · jingga 26–<32 · merah ≥32' :
      metric === 'humidity' ? 'Kelembapan %' :
      [metric !== 'wind' && 'Biru tua: hujan', metric !== 'condition' && 'Panah menuju · km/jam'].filter(Boolean).join(' · ')),
    weather.enabled && weather.items[0] && (weather.items[0].village + ' · berlaku ' +
      wib(weather.items[0].valid) + ' · terbit ' + wib(weather.items[0].issued)),
    wildfires.enabled && 'FIRMS · titik panas',
    warnings.enabled && 'Jingga · peringatan',
    (bmkg.enabled || earthquakes.enabled) && 'Ukuran: magnitudo · km: merah <60, cokelat 60–<300, ungu ≥300',
    (weather.enabled || warnings.enabled || bmkg.enabled) && 'Sumber: BMKG',
    earthquakes.enabled && 'USGS',
  ].filter(Boolean).join(' · ');

  const [lang, setLang] = useState('id-ID');
  const voice = useVoiceCommands((command: Command, signal) => {
    switch (command.type) {
      case 'forecast':
      case 'report':
        return report(command, async path => {
          try {
            signal.throwIfAborted();
            const response = await fetch(API_BASE + '/api/osint/' + path, {signal, cache:'no-store'});
            if (response.ok) return await response.json();
          } catch { /* Keep independent sections readable on a partial failure. */ }
          return {status:'unavailable'};
        }, counts);
      case 'view': {
        breakFollow();
        const reset = command.value === 'jabodetabek';
        mapRef.current?.easeTo({ center: [...places[command.value]], zoom: reset ? 9 : 14,
          ...(reset && { bearing: 0, pitch: 0 }), duration: 550 });
        return 'Peta · ' + command.value;
      }
      case 'mode': applyMode(command.value); return 'Mode · ' + command.value;
      case 'theme': theme(command.value); return 'Tema · ' + command.value;
      case 'bmkg': bmkg.setEnabled(command.value); break;
      case 'weather': chooseMetric(command.value ? 'condition' : 'off'); break;
      case 'warnings': warnings.setEnabled(command.value); break;
      case 'traffic': traffic(command.value); break;
      case 'earthquakes': earthquakes.setEnabled(command.value); break;
      case 'wildfires': wildfires.setEnabled(command.value); break;
    }
    const names = { traffic: 'Lalu lintas', earthquakes: 'Gempa', wildfires: 'Karhutla',
      bmkg: 'Gempa BMKG', weather: 'Cuaca BMKG', warnings: 'Peringatan BMKG' };
    return names[command.type] + (command.value ? ' · diminta' : ' · nonaktif');
  });
  function close() {
    voice.stop();
    setOpen(false);
  }

  useEffect(() => {
    const container = mapRef.current?.getCanvasContainer();
    if (!container || mode === 'Normal') return;
    container.dataset.optic = mode;
    return () => { delete container.dataset.optic; };
  }, [mode, mapRef]);

  return (
    <>
      <button type="button" title="Lapisan & filter" aria-label="Lapisan & filter" aria-expanded={open}
        onClick={() => open ? close() : setOpen(true)}
        className="grid place-items-center w-8 h-8 rounded-lg hover:bg-surface-container aria-expanded:bg-secondary-container">
        <SlidersHorizontal className="w-4 h-4" />
      </button>
      {legend && !open && (
        <span className="absolute bottom-full mb-2 right-0 rounded-lg bg-surface px-2 py-1 border border-outline text-[11px] w-[min(240px,65vw)] pointer-events-none">
          <b>{mode}</b> · {legend}
        </span>
      )}
      {open && (
        <section aria-label="Pengaturan peta"
          className="absolute right-12 bottom-0 md:bottom-16 z-10 w-[min(280px,calc(100vw-72px))] max-h-[calc(100dvh-160px)] overflow-auto custom-scroll rounded-2xl p-3 border border-outline bg-surface shadow-sm text-xs space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="font-semibold text-sm">Lapisan & filter</h2>
            <button type="button" aria-label="Tutup pengaturan" onClick={close}><X size={16} /></button>
          </div>
          <div className="space-y-2">
            <div className="flex gap-2">
              <button type="button" aria-label="Ringkasan Suara tanpa mikrofon" onClick={voice.brief}
                className="min-h-11 flex-1 bg-secondary-container text-on-secondary-container rounded-lg font-semibold">
                Ringkasan Suara
              </button>
              <button type="button" aria-label="Stop Audio dan mikrofon" onClick={() => voice.stop(true)}
                className="min-h-11 min-w-11 px-2 border border-outline rounded-lg">Stop Audio</button>
            </div>
            <div className="flex gap-2">
              <button type="button" aria-pressed={voice.listening} aria-label="Mikrofon perintah suara"
                onClick={() => voice.listen(lang)}
                className="min-h-11 min-w-11 flex items-center justify-center flex-1 gap-2 rounded-lg bg-surface-container">
                <Mic size={16} />{voice.listening ? 'Mendengarkan · Stop' : 'Tekan dan bicara'}
              </button>
              <select aria-label="Bahasa perintah" value={lang} disabled={voice.listening}
                onChange={e => setLang(e.target.value)} className="bg-surface border border-outline px-2 rounded-lg">
                <option value="id-ID">ID</option><option value="en-US">EN</option>
              </select>
            </div>
            <p aria-live="polite" aria-atomic="true" className="whitespace-pre-line leading-5 break-words">{voice.feedback}</p>
            <p aria-live="assertive" aria-atomic="true">{voice.error}</p>
            <p className="text-[11px] text-on-surface-variant">
              Coba “bantuan” atau “cuaca Depok”. Esc berhenti. Browser dapat memproses suara secara daring.
            </p>
          </div>
          <div role="group" aria-label="Mode situasi" className="grid grid-cols-4 p-1 rounded-xl bg-surface-container">
            {(['Normal', 'FLIR', 'NVG', 'CRT'] as const).map(value => (
              <button type="button" key={value} aria-pressed={value === mode} onClick={() => applyMode(value)}
                className="py-2 rounded-lg font-medium aria-pressed:bg-surface aria-pressed:text-secondary aria-pressed:shadow-sm">
                {value}
              </button>
            ))}
          </div>
          <p className="leading-5">FLIR · Suhu BMKG dan titik panas NASA FIRMS.<br />
            NVG · Kondisi, angin dan peringatan BMKG.<br />
            CRT · Gempa BMKG dan USGS.<br />
            Prakiraan per wilayah, bukan radar atau sensor kamera IR/NVG. Normal mematikan lapisan situasi.
          </p>
          <label className="block">Cuaca BMKG
            <select className="block w-full rounded-lg bg-surface border border-outline p-2 mt-1"
              value={metric} onChange={e => chooseMetric(e.target.value as Metric)}>
              {Object.entries(metrics).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          {legend && <p className="leading-5 font-medium">{legend}</p>}
          {([['Gempa USGS', earthquakes], ['NASA FIRMS / Hotspot', wildfires]] as const).map(([label, layer]) => (
            <div key={label}>
              <label className="flex items-center gap-2 cursor-pointer font-medium">
                <input type="checkbox" checked={layer.enabled} onChange={e => layer.setEnabled(e.target.checked)} />
                {label}
              </label>
              {layer.enabled && <p role="status" className="mt-1 pl-5 text-on-surface-variant text-[11px]">{layer.status}</p>}
            </div>
          ))}
          <fieldset className="space-y-2 border-y border-outline py-2">
            {([['Gempa BMKG', bmkg], ['Cuaca Jabodetabek (BMKG)', weather],
              ['Peringatan Dini BMKG', warnings]] as const).map(([label, layer]) => (
              <div key={label}>
                {layer !== weather && <label className="flex items-center gap-2 cursor-pointer font-medium">
                  <input type="checkbox" checked={layer.enabled} onChange={e => layer.setEnabled(e.target.checked)} />
                  {label}
                </label>}
                {layer.enabled && layer.status && (
                  <p role="status" className="mt-1 pl-5 text-on-surface-variant text-[11px]">
                    {layer.status} · Sumber: BMKG
                  </p>
                )}
                {layer.enabled && 'latestPoint' in layer && layer.latestPoint && (
                  <button type="button" className="ml-5 text-[11px] underline" onClick={() => {
                    breakFollow();
                    mapRef.current?.easeTo({ center: layer.latestPoint!, zoom: 10, duration: 550 });
                    close();
                  }}>Lihat gempa terbaru</button>
                )}
                {layer.enabled && 'items' in layer && layer.items.length > 0 && <BmkgCards items={layer.items} />}
              </div>
            ))}
          </fieldset>
        </section>
      )}
    </>
  );
}

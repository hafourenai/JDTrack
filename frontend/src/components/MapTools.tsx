'use client';

import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { Mic, SlidersHorizontal, X } from 'lucide-react';
import { useBmkg } from '@/hooks/useBmkg';
import { BmkgCards } from './BmkgCards';
import { useHazard } from '@/hooks/useHazard';
import { useWind } from '@/hooks/useWind';
import { useForecastLayer } from '@/hooks/useForecastLayer';
import { metrics, modeLabels, preset, wib, type Metric, type Mode } from '@/lib/hazards';
import { useVoiceCommands } from '@/hooks/useVoiceCommands';
import { API_BASE } from '@/lib/env';
import { report } from '@/lib/briefing';
import { places, type Counts, type Command } from '@/lib/voice';
import type { ThemePreference } from '@/types/transit';

export type Tool = 'layers' | 'voice' | null;

const descriptions = {
  Normal: 'Peta utama · Transit dan lalu lintas',
  FLIR: 'Suhu udara BMKG dan titik panas NASA FIRMS',
  NVG: 'Kondisi, hujan, angin dan peringatan dini BMKG',
  CRT: 'Gempa BMKG dan USGS',
};

function Scale({ metric }: { metric: Metric }) {
  const temperature = metric === 'temperature';
  if (!temperature && metric !== 'humidity') return null;
  const colors = temperature ? ['#0369a1','#a34a05','#b91c1c'] : ['#45617a','#006077','#006644'];
  const labels = temperature ? ['<26 °C','26–<32 °C','≥32 °C'] : ['<60%','60–<80%','≥80%'];
  return <div className="flex text-center text-xs">
    {labels.map((label,i) => <span key={label} className="flex-1 pt-1 border-t-4" style={{borderColor:colors[i]}}>{label}</span>)}
  </div>;
}

type Props = {
  panel: Tool;
  selectPanel: (value: Tool) => void;
  children: React.ReactNode;
  counts?: Counts;
  mapRef: MutableRefObject<MapLibreMap | null>;
  theme: (value: ThemePreference) => void;
  traffic: (value: boolean) => void;
  breakFollow: () => void;
};

export function MapTools({ panel, selectPanel, children, counts, mapRef, theme, traffic, breakFollow }: Props) {
  const layersOpen = panel === 'layers';
  const voiceOpen = panel === 'voice';
  const [mode, setMode] = useState<Mode>('Normal');
  const earthquakes = useHazard(mapRef, 'earthquakes');
  const wildfires = useHazard(mapRef, 'wildfires');

  const bmkg = useHazard(mapRef, 'bmkg');
  const weather = useBmkg(mapRef, 'weather');
  const warnings = useBmkg(mapRef, 'warnings');

  const [metric, setMetric] = useState<Metric>('off');
  const flow = mode === 'NVG' && (metric === 'combined' || metric === 'wind');
  useWind(mapRef, flow, weather.features);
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
      [metric !== 'wind' && 'Biru tua: hujan', metric !== 'condition' && '↑ Arah tujuan angin · km/jam'].filter(Boolean).join(' · ')),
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
      case 'mode': applyMode(command.value); return 'Mode · ' + modeLabels[command.value];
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
    selectPanel(null);
  }

  useEffect(() => {
    const container = mapRef.current?.getCanvasContainer();
    if (!container || mode === 'Normal') return;
    container.dataset.optic = mode;
    return () => { delete container.dataset.optic; };
  }, [mode, mapRef]);

  // The drawer can also be dismissed by switching navigation tabs.
  const wasVoiceOpen = useRef(false);
  useEffect(() => {
    if (wasVoiceOpen.current && !voiceOpen) voice.stop();
    wasVoiceOpen.current = voiceOpen;
  }, [voiceOpen]);

  const credit = weather.enabled || warnings.enabled || bmkg.enabled;
  return (
    <>
      <button type="button" className="tool-toggle compact-tool" aria-label="Kontrol" aria-expanded={!!panel}
        onClick={() => selectPanel(panel ? null : 'layers')}>
        <SlidersHorizontal size={16} />
      </button>
      <button type="button" aria-label="Lapisan & Cuaca" aria-expanded={layersOpen}
        onClick={() => selectPanel(layersOpen ? null : 'layers')} className="tool-toggle">
        <SlidersHorizontal size={17} />Lapisan
      </button>
      <button type="button" aria-label="Suara" aria-expanded={voiceOpen}
        onClick={() => selectPanel(voiceOpen ? null : 'voice')} className="tool-toggle">
        <Mic size={17} />Suara
      </button>
      {legend && (
        <div className="map-key" aria-label="Legenda aktif">
          <b>{weather.enabled && metric !== preset(mode).metric ? metrics[metric] : modeLabels[mode]}</b>
          {credit && <strong>Sumber: BMKG</strong>}
          {wildfires.enabled && <span>FIRMS</span>}
          {earthquakes.enabled && <span>USGS</span>}
          {!!weather.features.length && metric === 'temperature' && <>
            <span className="heat-scale">22–36 °C</span>
            <span className="basis-full">Interpolasi visual dari {weather.features.length} titik pantau BMKG</span>
          </>}
          {!!weather.features.length && flow && <>
            <span>km/jam</span>
            <span className="basis-full">Interpolasi arah angin dari {weather.features.length} titik BMKG</span>
          </>}
        </div>
      )}
      {panel && (
        <section className="tool-panel custom-scroll" aria-label={voiceOpen ? 'Asisten suara' : 'Lapisan & Cuaca'}>
          <div className="flex items-center justify-between">
            <h2 className="font-headline font-bold text-lg">{voiceOpen ? 'Suara' : 'Lapisan & Cuaca'}</h2>
            <button type="button" className="sm:hidden ml-auto px-2 text-secondary font-semibold"
              onClick={() => selectPanel(voiceOpen ? 'layers' : 'voice')}>{voiceOpen ? 'Lapisan' : 'Suara'}</button>
            <button type="button" className="grid place-items-center w-11 h-11" aria-label="Tutup panel" onClick={close}><X size={18} /></button>
          </div>
          {voiceOpen ? (
          <div className="space-y-3">
            <div className="flex gap-2">
              <button type="button" aria-label="Ringkasan Suara tanpa mikrofon" onClick={voice.brief}
                className="min-h-11 flex-1 bg-primary text-on-primary rounded-lg font-semibold">
                Ringkasan Suara
              </button>
              <button type="button" aria-label="Stop Audio dan mikrofon" onClick={() => voice.stop(true)}
                className="min-h-11 min-w-11 px-2 border border-outline rounded-lg">Stop · Esc</button>
            </div>
            <div className="flex gap-2">
              <button type="button" aria-pressed={voice.listening} aria-label="Tekan dan bicara · Mikrofon perintah suara"
                onClick={() => voice.listen(lang)}
                className="min-h-11 min-w-11 flex items-center justify-center flex-1 gap-2 rounded-lg bg-surface-container">
                <Mic size={16} />{voice.listening ? 'Mendengarkan · Stop' : 'Tekan dan bicara'}
              </button>
              <select aria-label="Bahasa perintah" value={lang} disabled={voice.listening}
                onChange={e => setLang(e.target.value)} className="bg-surface border border-outline px-2 rounded-lg">
                <option value="id-ID">ID</option><option value="en-US">EN</option>
              </select>
            </div>
            <p aria-live="polite" aria-atomic="true" className="whitespace-pre-line leading-6 text-sm break-words select-text bg-surface-container rounded-lg p-3 text-on-surface">{voice.feedback || 'Dengarkan ringkasan tanpa mikrofon atau tekan dan bicara.'}</p>
            <p className="text-error font-medium" aria-live="assertive" aria-atomic="true">{voice.error}</p>
            <p className="text-[11px] text-on-surface-variant">
              Coba “bantuan” atau “cuaca Depok”. Esc berhenti. Browser dapat memproses suara secara daring.
            </p>
          </div>
          ) : (
          <>
          <div role="group" aria-label="Mode situasi" className="grid gap-1">
            {(['Normal', 'FLIR', 'NVG', 'CRT'] as const).map(value => (
              <button type="button" key={value} aria-pressed={value === mode} onClick={() => applyMode(value)}
                className="text-left rounded-lg p-2 border border-transparent hover:bg-surface-container aria-pressed:bg-primary-container aria-pressed:border-primary aria-pressed:text-on-primary-container">
                <span className="flex justify-between font-semibold text-sm">{modeLabels[value]}
                  {value !== 'Normal' && <small className="font-medium">{value}</small>}</span>
                {descriptions[value]}
              </button>
            ))}
          </div>
          <p className="text-on-surface-variant">Prakiraan per wilayah, bukan radar atau sensor kamera. Normal mematikan lapisan situasi.</p>
          {children}
          <label className="block">Cuaca BMKG
            <select className="block w-full rounded-lg bg-surface border border-outline p-2 mt-1"
              value={metric} onChange={e => chooseMetric(e.target.value as Metric)}>
              {Object.entries(metrics).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <Scale metric={metric} />
          {legend && <p className="leading-5 p-2 rounded-lg bg-surface-container">{legend}</p>}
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
          </>
          )}
        </section>
      )}
    </>
  );
}

'use client';

import { useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { Mic, Pause, Play, SlidersHorizontal, X } from 'lucide-react';
import { useBmkg } from '@/hooks/useBmkg';
import { BmkgCards } from './BmkgCards';
import { useWarningLayers } from './TransitMap';
import { warningBounds, warningPadding, warningTime } from '@/lib/bmkgWarnings';
import { useHazard } from '@/hooks/useHazard';
import { useRain } from '@/hooks/useRain';
import { classifyRain, motionAllowed, rainLegend } from '@/lib/weatherVisual';
import { useWind } from '@/hooks/useWind';
import { useForecastLayer } from '@/hooks/useForecastLayer';
import { metrics, modeLabels, preset, weatherView, type Metric, type Mode } from '@/lib/hazards';
import { useVoiceCommands } from '@/hooks/useVoiceCommands';
import { API_BASE } from '@/lib/env';
import { report } from '@/lib/briefing';
import { places, type Counts, type Command } from '@/lib/voice';
import type { ThemePreference } from '@/types/transit';

export type Tool = 'layers' | 'voice' | null;

const metricOptions = Object.keys(metrics) as Metric[];

export function WeatherMenu({ metric, chooseMetric }: {
  metric: Metric;
  chooseMetric: (value: Metric) => void;
}) {
  return (
    <div className="weather-menu" role="radiogroup" aria-label="Cuaca BMKG">
      {metricOptions.map((value, index) => {
        const active = metric === value;
        return (
          <button key={value} type="button" role="radio" aria-checked={active}
            tabIndex={active ? 0 : -1} onClick={() => chooseMetric(value)}
            onKeyDown={event => {
              const count = metricOptions.length;
              let next: number;
              switch (event.key) {
                case 'ArrowLeft': next = (index + count - 1) % count; break;
                case 'ArrowRight': next = (index + 1) % count; break;
                case 'ArrowUp': next = (index + count - 2) % count; break;
                case 'ArrowDown': next = (index + 2) % count; break;
                case 'Home': next = 0; break;
                case 'End': next = count - 1; break;
                default: return;
              }
              event.preventDefault();
              const button = event.currentTarget.parentElement?.children[next] as HTMLButtonElement;
              button.focus();
              chooseMetric(metricOptions[next]);
            }}>
            {metrics[value]}
          </button>
        );
      })}
    </div>
  );
}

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
  const [playing, setPlaying] = useState(true);
  const [reduced, setReduced] = useState(true);
  useEffect(() => {
    const media = matchMedia('(prefers-reduced-motion: reduce)');
    const sync = () => setReduced(media.matches);
    sync();
    media.addEventListener('change', sync);
    return () => media.removeEventListener('change', sync);
  }, []);
  const earthquakes = useHazard(mapRef, 'earthquakes');
  const wildfires = useHazard(mapRef, 'wildfires');

  const bmkg = useHazard(mapRef, 'bmkg');
  const weather = useBmkg(mapRef, 'weather');
  const warnings = useBmkg(mapRef, 'warnings');
  useWarningLayers(mapRef,warnings.enabled,warnings.polygons);
  function focusWarning(features: GeoJSON.Feature[]) {
    const bounds=warningBounds(features);
    if (!bounds) return;
    breakFollow();
    mapRef.current?.fitBounds(bounds,{padding:warningPadding(window.innerWidth,window.innerHeight),
      duration:window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 650,maxZoom:12});
    selectPanel(null);
  }

  const [metric, setMetric] = useState<Metric>('off');
  const { flow, conditions, heading } = weatherView(metric, weather.enabled);
  const animate = motionAllowed(playing, reduced);
  const sites = useMemo(() => conditions ? weather.features.filter(point => {
    const rain = classifyRain(point.properties?.condition);
    return rain.isRain || (animate && rain.hasThunder);
  }) : [], [conditions, weather.features, animate]);
  const raining = sites.filter(point => classifyRain(point.properties?.condition).isRain).length;
  const total = weather.features.length;
  useWind(mapRef, flow, weather.features, animate, raining > 0);
  useRain(mapRef, sites, animate);
  useForecastLayer(mapRef, metric, weather.features);
  function chooseMetric(value: Metric) {
    setMetric(value);
    weather.setEnabled(value !== 'off');
  }
  function applyMode(value: Mode) {
    const config = preset(value);
    chooseMetric(config.metric);
    wildfires.setEnabled(config.fire);
    warnings.setEnabled(config.alerts);
    earthquakes.setEnabled(config.quakes);
    bmkg.setEnabled(config.quakes);
  }
  const hazards = [
    ['Peringatan Dini BMKG', warnings], ['Gempa BMKG', bmkg],
    ['Gempa USGS', earthquakes], ['Hotspot NASA FIRMS', wildfires],
  ] as const;
  const active = weather.enabled || hazards.some(([, layer]) => layer.enabled);
  const optic = weather.enabled ? (metric === 'temperature' ? 'FLIR' : 'NVG')
    : warnings.enabled ? 'NVG' : wildfires.enabled ? 'FLIR' : active ? 'CRT' : null;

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
    if (!container || !optic) return;
    container.dataset.optic = optic;
    return () => { delete container.dataset.optic; };
  }, [optic, mapRef]);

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
      <button type="button" aria-label="Lapisan" aria-expanded={layersOpen}
        onClick={() => selectPanel(layersOpen ? null : 'layers')} className="tool-toggle">
        <SlidersHorizontal size={17} />Lapisan
      </button>
      <button type="button" aria-label="Suara" aria-expanded={voiceOpen}
        onClick={() => selectPanel(voiceOpen ? null : 'voice')} className="tool-toggle">
        <Mic size={17} />Suara
      </button>
      {active && (
        <div className="map-key" aria-label="Legenda aktif">
          <b>{heading || 'Peringatan & Bencana'}</b>
          {credit && <strong>Sumber: BMKG</strong>}
          {wildfires.enabled && <span>FIRMS</span>}
          {earthquakes.enabled && <span>USGS</span>}
          {!!weather.features.length && metric === 'temperature' && <>
            <span className="heat-scale">22–36 °C</span>
            <span className="basis-full">Interpolasi visual dari {weather.features.length} titik pantau BMKG</span>
          </>}
          {conditions && total > 0 && (raining ? <>
            <span className="basis-full">Ilustrasi hujan dari {raining}/{total} titik prakiraan BMKG. Bukan radar hujan.</span>
            <span className="basis-full">{rainLegend.map(({label,color},i) =>
              <span key={label}>{i > 0 && ' · '}<span style={{borderBottom: '2px solid ' + color}}>{label}</span></span>)}</span>
          </> : <span className="basis-full">Tidak ada prakiraan hujan di {total} titik BMKG.</span>)}
          {!!weather.features.length && flow && <>
            <span className="basis-full">Interpolasi arah angin dari {total} titik BMKG · km/jam</span>
          </>}
        </div>
      )}
      {panel && (
        <section className="tool-panel custom-scroll" aria-label={voiceOpen ? 'Asisten suara' : 'Lapisan'}>
          <div className="flex items-center justify-between">
            <h2 className="font-headline font-bold text-lg">{voiceOpen ? 'Suara' : 'Lapisan'}</h2>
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
          <section className="space-y-2 pb-3 border-b border-outline">
            <h3 className="font-semibold">Cuaca BMKG</h3>
            <WeatherMenu metric={metric} chooseMetric={chooseMetric} />
            {(flow || conditions) && <button type="button" aria-pressed={animate} disabled={reduced}
              className="flex items-center gap-2 py-2 text-primary disabled:text-on-surface-variant"
              onClick={() => setPlaying(v => !v)}>
              {animate ? <Pause size={15}/> : <Play size={15}/>} Animasi cuaca{reduced && ' · Gerak dikurangi'}
            </button>}
            <p>Prakiraan per wilayah, bukan radar atau sensor kamera.</p>
            <Scale metric={metric} />
            {flow && <p>↑ Arah tujuan angin · km/jam</p>}
            {weather.enabled && weather.status && <p role="status">{weather.status}</p>}
            {weather.enabled && weather.items.length > 0 && <details>
              <summary className="cursor-pointer font-medium py-2">Prakiraan per wilayah ({weather.items.length})</summary>
              <BmkgCards items={weather.items} />
            </details>}
          </section>
          {active && <button type="button" className="text-sm font-semibold text-primary py-2"
            onClick={() => applyMode('Normal')}>Matikan lapisan aktif</button>}
          {children}
          <fieldset className="space-y-2">
            <legend className="font-semibold mb-1">Peringatan & Bencana</legend>
            {hazards.map(([label, layer]) => (
              <div key={label}>
                <label className="flex items-center gap-2 cursor-pointer min-h-9">
                  <input type="checkbox" checked={layer.enabled} onChange={e => layer.setEnabled(e.target.checked)} />
                  {label}
                </label>
                {layer.enabled && layer.status && <p role="status">{layer.status}</p>}
                {layer === bmkg && bmkg.enabled && bmkg.latestPoint && (
                  <button type="button" className="ml-5 underline" onClick={() => {
                    breakFollow();
                    mapRef.current?.easeTo({ center: bmkg.latestPoint!, zoom: 10, duration: 550 });
                    close();
                  }}>Lihat gempa terbaru</button>
                )}
                {layer === warnings && warnings.enabled && <>
                  {warnings.snapshot?.fetched_at && <p>Diperbarui {warningTime(warnings.snapshot.fetched_at)}</p>}
                  <BmkgCards items={warnings.items} onFocus={focusWarning} />
                </>}
              </div>
            ))}
            {warnings.enabled && <p>Severity BMKG: Extreme · Severe · Moderate · Minor · Unknown/lainnya</p>}
            {(bmkg.enabled || earthquakes.enabled) && <p>Ukuran: magnitudo · km: merah &lt;60, cokelat 60–&lt;300, ungu ≥300</p>}
          </fieldset>
          </>
          )}
        </section>
      )}
    </>
  );
}

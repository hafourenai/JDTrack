import { classifyRain, rainId, rainLayer, rainSource } from '@/lib/weatherVisual';
import { heatWeight } from '@/lib/flow';
import { useEffect, type MutableRefObject } from 'react';
import { Popup, type Map as LibreMap, type MapMouseEvent } from 'maplibre-gl';
import { forecastText, wind, type Metric } from '@/lib/hazards';
import type { Forecast } from './useBmkg';

function badge(p: Forecast, metric: Metric, dark: boolean) {
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d')!;
  const rain = classifyRain(p.condition);
  const condition = metric === 'condition' || metric === 'combined';
  const thunder = condition && rain.hasThunder;
  const temp = p.temperature;
  const color = metric === 'temperature' ? temp == null ? '#475569' :
    temp < 26 ? '#0369a1' : temp < 32 ? '#a34a05' : '#b91c1c' :
    metric === 'humidity' ? (p.humidity == null ? '#475569' : p.humidity < 60 ? '#45617a' :
      p.humidity < 80 ? '#006077' : '#006644') : condition && rain.isRain ? rain.color :
      dark ? '#334155' : '#475569';
  const speed = p.wind == null ? '—' : p.wind + ' km/jam';
  const lines = metric === 'temperature' ? [temp == null ? '—' : temp + '°C'] :
    metric === 'humidity' ? [p.humidity == null ? '—' : p.humidity + '%'] :
    metric === 'wind' ? [speed] : metric === 'combined' ? [p.condition || '—', speed] : [p.condition || '—'];
  const font = 'bold 12px sans-serif';
  ctx.font = font;
  const inset = thunder ? 10 : 0;
  const w = canvas.width = Math.ceil(Math.min(150, Math.max(...lines.map(s => ctx.measureText(s).width)))) + 18 + inset;
  const h = canvas.height = 10 + 16 * lines.length;
  ctx.font = font;
  ctx.beginPath();
  ctx.roundRect(1,1,w-2,h-2,9);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.strokeStyle = thunder ? '#F7C972' : '#fff';
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.fillStyle = '#fff';
  ctx.textAlign = 'center';
  lines.forEach((s,i) => ctx.fillText(s,(w+inset)/2,17+i*16,w-12-inset));
  if (thunder) {
    ctx.fillStyle = '#F7C972';
    ctx.beginPath();
    ctx.moveTo(8, 5);
    ctx.lineTo(3, 13);
    ctx.lineTo(6, 13);
    ctx.lineTo(4, 20);
    ctx.lineTo(10, 10);
    ctx.lineTo(7, 10);
    ctx.fill();
  }
  return ctx.getImageData(0,0,w,h);
}

function arrow() {
  const ctx = document.createElement('canvas').getContext('2d')!;
  ctx.beginPath();
  ctx.moveTo(12,2);
  ctx.lineTo(21,21);
  ctx.lineTo(12,16);
  ctx.lineTo(3,21);
  ctx.closePath();
  ctx.fillStyle = '#0369a1';
  ctx.fill();
  ctx.strokeStyle = 'white';
  ctx.lineWidth = 2;
  ctx.stroke();
  return ctx.getImageData(0,0,24,24);
}

export function useForecastLayer(ref: MutableRefObject<LibreMap | null>, metric: Metric,
  features: GeoJSON.Feature<GeoJSON.Point>[]) {
  useEffect(() => {
    const map = ref.current;
    if (!map || metric === 'off' || !features.length) return;
    const id = 'jd-weather';
    const temp = 'jd-weather-temp-src';
    const heat = 'jd-weather-temp';
    const direction = id + '-arrow';
    const images = features.map((_,i) => id + i);
    let popup: Popup | undefined;
    const rows = features.map(f => f.properties as Forecast);
    const data = features.map((f,i) => ({ ...f, properties: {
      index: i, image: images[i], angle: wind(rows[i].direction).angle ?? -1,
    }}));
    const attach = () => {
      if (!map.getLayer('stops-rail') || map.getSource(id)) return;
      const dark = document.documentElement.classList.contains('dark');
      if (metric === 'condition' || metric === 'combined') {
        const samples = features.flatMap((f,i) => {
          const { isRain, weight } = classifyRain(rows[i].condition);
          return isRain ? [{ ...f, properties: { weight } }] : [];
        });
        if (samples.length) {
          map.addSource(rainSource, { type: 'geojson', data: { type: 'FeatureCollection', features: samples } });
          map.addLayer(rainLayer(dark), map.getLayer('jd-bmkg-cap-fill') ? 'jd-bmkg-cap-fill' : 'traffic-corridors-line');
        }
      }
      if (metric === 'temperature') {
        const samples = features.flatMap((f,i) => {
          const temperature = rows[i].temperature;
          return Number.isFinite(temperature) ? [{
            ...f, properties: { temperature, weight: heatWeight(temperature) },
          }] : [];
        });
        map.addSource(temp, { type: 'geojson', data: { type: 'FeatureCollection', features: samples } });
        map.addLayer({
          id: heat, type: 'heatmap', source: temp,
          paint: {
            'heatmap-weight': ['get', 'weight'],
            'heatmap-radius': ['interpolate', ['linear'], ['zoom'], 8, 42, 11, 155, 14, 330],
            'heatmap-opacity': 0.47,
            'heatmap-color': ['interpolate', ['linear'], ['heatmap-density'],
              0, 'rgba(62,113,157,0)', 0.12, '#427DAA', 0.38, '#6EB8AE',
              0.58, '#E4C47C', 0.8, '#D98855', 1, '#AD4545'],
          },
        }, map.getLayer('jd-bmkg-cap-fill') ? 'jd-bmkg-cap-fill' : 'traffic-corridors-line');
      }
      rows.forEach((p,i) => map.addImage(images[i], badge(p,metric,dark)));
      map.addSource(id, { type:'geojson', data: { type:'FeatureCollection', features:data } });
      map.addLayer({ id, source:id, type:'symbol', layout:{
        'icon-image':['get','image'], 'icon-anchor':'bottom', 'icon-ignore-placement':true, 'icon-allow-overlap':true,
      }});
      if (metric === 'combined' || metric === 'wind') {
        map.addImage(direction, arrow());
        map.addLayer({id:direction, source:id, type:'symbol', filter:['>=',['get','angle'],0],
          layout:{ 'icon-image':direction, 'icon-rotate':['get','angle'], 'icon-rotation-alignment':'map',
            'icon-allow-overlap':true, 'icon-ignore-placement':true },
          paint:{ 'icon-translate':[0,12], 'icon-translate-anchor':'viewport' }});
      }
    };
    const click = (e: MapMouseEvent) => {
      if (!map.getLayer(id)) return;
      const layers = [id,direction].filter(l => map.getLayer(l));
      const hit = map.queryRenderedFeatures(e.point,{layers})[0];
      if (!hit) return;
      popup?.remove();
      popup = new Popup({className:'hazard-popup forecast-popup', maxWidth:'min(300px, 90vw)'}).setLngLat(e.lngLat)
        .setText(forecastText(rows[hit.properties.index])).addTo(map);
    };
    map.on('style.load',attach);
    map.on('click',click);
    attach();
    return () => {
      popup?.remove();
      map.off('style.load',attach);
      map.off('click',click);
      if (!ref.current) return;
      for (const l of [direction,id,heat,rainId]) if (map.getLayer(l)) map.removeLayer(l);
      if (map.getSource(rainSource)) map.removeSource(rainSource);
      if (map.getSource(temp)) map.removeSource(temp);
      if (map.getSource(id)) map.removeSource(id);
      for (const image of [...images,direction]) if (map.hasImage(image)) map.removeImage(image);
    };
  }, [ref,metric,features]);
}

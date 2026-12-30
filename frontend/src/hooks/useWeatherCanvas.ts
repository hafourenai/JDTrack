import { useEffect, type MutableRefObject } from 'react';
import type { Map } from 'maplibre-gl';
import { vector } from '@/lib/flow';
import type { Forecast } from './useBmkg';

export type WeatherPoints = GeoJSON.Feature<GeoJSON.Point>[];
export type WeatherRef = MutableRefObject<Map | null>;
export function projectSite(map: Map, point: WeatherPoints[number]) {
  const { wind, direction } = point.properties as Forecast;
  const v = vector(wind, direction);
  const [lon, lat] = point.geometry.coordinates;
  const a = map.project([lon, lat]);
  if (!v) return { x: a.x, y: a.y, v: null };
  // Project a short geographic step to account for bearing and pitch.
  const b = map.project([lon + v.x * 1e-5 / Math.cos(lat * Math.PI / 180), lat - v.y * 1e-5]);
  const k = Math.hypot(v.x, v.y) / (a.dist(b) || 1);
  return { x: a.x, y: a.y, v: { x: (b.x-a.x)*k, y: (b.y-a.y)*k } };
}

export type Renderer = (ctx: CanvasRenderingContext2D, points: WeatherPoints, animate: boolean, subdued: boolean) => {
  resize(width: number, height: number): void;
  project(map: Map): void;
  draw(dt: number, dark: boolean): boolean;
};

export function useWeatherCanvas(ref: WeatherRef, enabled: boolean, points: WeatherPoints,
  animate: boolean, name: 'wind' | 'rain', renderer: Renderer, subdued = false) {
  useEffect(() => {
    const map = ref.current;
    if (!enabled || !map || !points.length) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'absolute inset-0 pointer-events-none';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.dataset[name] = 'true';
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    map.getCanvasContainer().append(canvas);
    const scene = renderer(ctx, points, animate, subdued);
    let width = 0, height = 0, frame = 0, last = 0;
    function draw(now: number) {
      if (document.hidden) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      ctx!.clearRect(0, 0, width, height);
      const active = scene.draw(dt, document.documentElement.classList.contains('dark'));
      if (animate && active) frame = requestAnimationFrame(draw);
    }
    const sync = () => {
      cancelAnimationFrame(frame);
      if (document.hidden) return;
      const box = map.getContainer();
      if (width !== box.clientWidth || height !== box.clientHeight) {
        width = box.clientWidth;
        height = box.clientHeight;
        const ratio = Math.min(devicePixelRatio, 1.5);
        canvas.width = width * ratio;
        canvas.height = height * ratio;
        canvas.style.width = width + 'px';
        canvas.style.height = height + 'px';
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        scene.resize(width, height);
      }
      scene.project(map);
      draw(performance.now());
    };
    map.on('move', sync).on('resize', sync).on('style.load', sync);
    document.addEventListener('visibilitychange', sync);
    sync();
    return () => {
      cancelAnimationFrame(frame);
      map.off('move', sync).off('resize', sync).off('style.load', sync);
      document.removeEventListener('visibilitychange', sync);
      canvas.remove();
    };
  }, [ref, enabled, points, animate, name, renderer, subdued]);
}

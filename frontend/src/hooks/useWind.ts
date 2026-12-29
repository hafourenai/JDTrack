import { useEffect, type MutableRefObject } from 'react';
import type { Map } from 'maplibre-gl';
import { interpolateWind, vector, type WindSite } from '@/lib/flow';
import type { Forecast } from './useBmkg';

export function useWind(ref: MutableRefObject<Map | null>, enabled: boolean, points: GeoJSON.Feature<GeoJSON.Point>[]) {
  useEffect(() => {
    const map = ref.current;
    if (!enabled || !map || !points.length) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'absolute inset-0 pointer-events-none';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.dataset.wind = 'true';
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    map.getCanvasContainer().append(canvas);
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    let sites: WindSite[] = [];
    let particles: { x: number; y: number; life: number }[] = [];
    let width = 0, height = 0, frame = 0, last = 0;
    function draw(now: number) {
      if (document.hidden) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      ctx!.clearRect(0, 0, width, height);
      ctx!.strokeStyle = document.documentElement.classList.contains('dark') ? '#82d8e5' : '#095878';
      ctx!.lineCap = 'round';
      for (const p of particles) {
        const v = interpolateWind(sites, p.x, p.y);
        const speed = Math.hypot(v.x, v.y);
        if (speed < 0.01) continue;
        if (!reduce.matches) {
          // Visual speed in pixels per second scales with BMKG km/h.
          p.x += v.x * dt * 2;
          p.y += v.y * dt * 2;
          p.life -= dt;
          if (p.life <= 0 || p.x < 0 || p.y < 0 || p.x > width || p.y > height) {
            p.x = Math.random() * width;
            p.y = Math.random() * height;
            p.life = 5;
          }
        }
        const scale = Math.min(7, 3 + speed / 5) / speed;
        for (let i = 0; i < 3; i++) {
          ctx!.globalAlpha = 0.58 - i * 0.17;
          ctx!.lineWidth = 1.6 - i * 0.45;
          ctx!.beginPath();
          ctx!.moveTo(p.x - i * v.x * scale, p.y - i * v.y * scale);
          ctx!.lineTo(p.x - (i+1) * v.x * scale, p.y - (i+1) * v.y * scale);
          ctx!.stroke();
        }
      }
      if (!reduce.matches && sites.some(s => s.v.x || s.v.y)) frame = requestAnimationFrame(draw);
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
        particles = Array.from({ length: width <= 480 ? 72 : 140 }, () => ({
          x: Math.random() * width, y: Math.random() * height, life: Math.random() * 5,
        }));
      }
      sites = [];
      for (const point of points) {
        const { wind, direction } = point.properties as Forecast;
        const v = vector(wind, direction);
        if (!v) continue;
        const [lon, lat] = point.geometry.coordinates;
        const a = map.project([lon, lat]);
        // Project a short geographic step to account for bearing and pitch.
        const b = map.project([lon + v.x * 1e-5 / Math.cos(lat * Math.PI / 180), lat - v.y * 1e-5]);
        const k = Math.hypot(v.x, v.y) / (a.dist(b) || 1);
        sites.push({ x: a.x, y: a.y, v: { x: (b.x-a.x)*k, y: (b.y-a.y)*k } });
      }
      draw(performance.now());
    };
    map.on('move', sync).on('resize', sync).on('style.load', sync);
    reduce.addEventListener('change', sync);
    document.addEventListener('visibilitychange', sync);
    sync();
    return () => {
      cancelAnimationFrame(frame);
      map.off('move', sync).off('resize', sync).off('style.load', sync);
      reduce.removeEventListener('change', sync);
      document.removeEventListener('visibilitychange', sync);
      canvas.remove();
    };
  }, [ref, enabled, points]);
}

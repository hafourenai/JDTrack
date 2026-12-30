import { interpolateWind, type WindSite } from '@/lib/flow';
import { projectSite, useWeatherCanvas, type Renderer, type WeatherRef, type WeatherPoints } from './useWeatherCanvas';

export function useWind(ref: WeatherRef, enabled: boolean, points: WeatherPoints, animate: boolean, subdued: boolean) {
  useWeatherCanvas(ref, enabled, points, animate, 'wind', windScene, subdued);
}

const windScene: Renderer = (ctx, points, animate, subdued) => {
  let sites: WindSite[] = [];
  let particles: { x: number; y: number; life: number }[] = [];
  let width = 0, height = 0;
  return {
    resize(w, h) {
      width = w;
      height = h;
      particles = Array.from({ length: width <= 480 ? 72 : 140 }, () => ({
        x: Math.random() * width, y: Math.random() * height, life: Math.random() * 5,
      }));
    },
    project(map) {
      sites = points.flatMap(point => {
        const { x, y, v } = projectSite(map, point);
        return v ? [{ x, y, v }] : [];
      });
    },
    draw(dt, dark) {
      ctx.strokeStyle = dark ? '#82d8e5' : '#095878';
      ctx.lineCap = 'round';
      for (const p of particles) {
        const v = interpolateWind(sites, p.x, p.y);
        const speed = Math.hypot(v.x, v.y);
        if (speed < 0.01) continue;
        if (animate) {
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
          ctx.globalAlpha = (0.58 - i * 0.17) * (subdued ? .64 : 1);
          ctx.lineWidth = 1.6 - i * 0.45;
          ctx.beginPath();
          ctx.moveTo(p.x - i * v.x * scale, p.y - i * v.y * scale);
          ctx.lineTo(p.x - (i+1) * v.x * scale, p.y - (i+1) * v.y * scale);
          ctx.stroke();
        }
      }
      return sites.some(s => s.v.x || s.v.y);
    },
  };
};

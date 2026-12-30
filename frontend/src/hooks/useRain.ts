import { classifyRain, dropCount, rainRadius, slant } from '@/lib/weatherVisual';
import { projectSite, useWeatherCanvas, type Renderer, type WeatherRef, type WeatherPoints } from './useWeatherCanvas';

export function useRain(ref: WeatherRef, points: WeatherPoints, animate: boolean) {
  useWeatherCanvas(ref, true, points, animate, 'rain', rainScene);
}

const rainScene: Renderer = (ctx, points, animate) => {
  let width = 0, height = 0, radius = 0, elapsed = 0;
  const sites = points.map(point => ({
    point, ...classifyRain(point.properties?.condition), x: 0, y: 0, tilt: 0, visible: false,
  }));
  const count = sites.filter(s => s.isRain).length;
  return {
    resize(w,h) { width = w; height = h; },
    project(map) {
      radius = rainRadius(map.getZoom());
      for (const site of sites) {
        const { x, y, v } = projectSite(map, site.point);
        site.x = x;
        site.y = y;
        site.tilt = slant(v);
        site.visible = x > -radius && y > -radius && x < width + radius && y < height + radius;
      }
    },
    draw(dt, dark) {
      if (animate) elapsed += dt;
      ctx.strokeStyle = dark ? '#A4D2EB' : '#245B85';
      ctx.lineWidth = 1.2;
      ctx.lineCap = 'round';
      let active = false;
      sites.forEach(({ x, y, visible, tilt, weight, hasThunder }, index) => {
        if (!visible) return;
        active = true;
        ctx.save();
        ctx.translate(x, y);
        ctx.beginPath();
        ctx.arc(0, 0, radius, 0, 2 * Math.PI);
        ctx.clip();
        const phase = (elapsed + index * 2.3) % 11;
        if (hasThunder && animate && phase < 2) {
          ctx.globalAlpha = .28 * Math.sin(phase * Math.PI / 2);
          ctx.beginPath();
          ctx.arc(0, 0, radius * (.2 + phase * .28), 0, 2 * Math.PI);
          ctx.stroke();
        }
        ctx.rotate(-Math.atan(tilt));
        ctx.globalAlpha = .22 + .24 * weight;
        const length = 4 + 6 * weight;
        const drops = dropCount(width, count, weight);
        ctx.beginPath();
        // Stable phases keep paused streaks anchored while panning.
        for (let i = 0; i < drops; i++) {
          const dx = radius * (2 * ((i * .618034 + index * .17) % 1) - 1);
          const span = Math.sqrt(radius * radius - dx * dx);
          const distance = 2 * span + length;
          const dy = (distance * ((i * .414214 + index * .31) % 1) +
            elapsed * (42 + 54 * weight)) % distance - span;
          ctx.moveTo(dx, dy);
          ctx.lineTo(dx, dy - length);
        }
        ctx.stroke();
        ctx.restore();
      });
      return active;
    },
  };
};

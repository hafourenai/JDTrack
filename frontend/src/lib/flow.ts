import { wind } from './hazards';

export function heatWeight(t?: number | null) {
  return typeof t === 'number' && Number.isFinite(t) ? Math.max(0, Math.min(1, (t - 22) / 14)) : 0;
}

type XY = { x: number; y: number };
export type WindSite = XY & { v: XY };

export function vector(speed: number | null, direction: string | null) {
  if (speed == null || !Number.isFinite(speed) || speed < 0) return null;
  if (!speed) return { x: 0, y: 0 };
  const { angle } = wind(direction);
  if (angle == null) return null;
  const radians = angle * Math.PI / 180;
  return { x: Math.sin(radians) * speed, y: -Math.cos(radians) * speed };
}

// Interpolate vector components so directions straddling north average correctly.
export function interpolateWind(sites: WindSite[], x: number, y: number) {
  let u = 0, v = 0, total = 0;
  for (const site of sites) {
    const d2 = (site.x - x) ** 2 + (site.y - y) ** 2;
    if (!d2) return site.v;
    u += site.v.x / d2;
    v += site.v.y / d2;
    total += 1 / d2;
  }
  return total ? { x: u / total, y: v / total } : { x: 0, y: 0 };
}

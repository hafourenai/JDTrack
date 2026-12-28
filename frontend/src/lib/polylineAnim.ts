import type { PatternPoint, VehicleState } from '@/types/transit';

export interface AnimatedVehicle {
  state: VehicleState;
  receivedAtMs: number;
  baseDistM: number | null;
  blendOffsetM: number;
}

const EARTH_M = 6_371_008.8;
const DEG_TO_RAD = Math.PI / 180;
const RAD_TO_DEG = 180 / Math.PI;
const M_PER_DEG_LAT = DEG_TO_RAD * EARTH_M;

function bearingDeg(aLon: number, aLat: number, bLon: number, bLat: number): number {
  const dLon = (bLon - aLon) * DEG_TO_RAD;
  const lat1 = aLat * DEG_TO_RAD;
  const lat2 = bLat * DEG_TO_RAD;
  const y = Math.sin(dLon) * Math.cos(lat2);
  const x =
    Math.cos(lat1) * Math.sin(lat2) -
    Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon);
  return (Math.atan2(y, x) * RAD_TO_DEG + 360) % 360;
}

export function projectDistOnPattern(lon: number, lat: number, pts: PatternPoint[]): number | null {
  if (pts.length < 2) return null;
  const scale = Math.cos(lat * DEG_TO_RAD);
  let bestDistSq = Infinity;
  let bestCum = pts[0].cum_dist_m;

  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i];
    const b = pts[i + 1];
    const ax = (a.lon - lon) * scale;
    const ay = a.lat - lat;
    const dx = (b.lon - a.lon) * scale;
    const dy = b.lat - a.lat;
    const denom = dx * dx + dy * dy;
    const t = denom === 0 ? 0 : Math.max(0, Math.min(1, -(ax * dx + ay * dy) / denom));
    const px = ax + t * dx;
    const py = ay + t * dy;
    const dSq = px * px + py * py;
    if (dSq < bestDistSq) {
      bestDistSq = dSq;
      bestCum = a.cum_dist_m + t * (b.cum_dist_m - a.cum_dist_m);
    }
  }
  return bestCum;
}

function findSegmentIndex(pts: PatternPoint[], distM: number): number {
  let lo = 0;
  let hi = pts.length - 2;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid + 1].cum_dist_m < distM) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function pointAtDistance(
  pts: PatternPoint[],
  distM: number
): { lon: number; lat: number; bearing: number } {
  const maxDist = pts[pts.length - 1].cum_dist_m;
  const targetDist = Math.max(0, Math.min(maxDist, distM));
  const idx = findSegmentIndex(pts, targetDist);
  const a = pts[idx];
  const b = pts[idx + 1];
  const segLen = Math.max(0.01, b.cum_dist_m - a.cum_dist_m);
  const ratio = Math.max(0, Math.min(1, (targetDist - a.cum_dist_m) / segLen));
  return {
    lon: a.lon + (b.lon - a.lon) * ratio,
    lat: a.lat + (b.lat - a.lat) * ratio,
    bearing: bearingDeg(a.lon, a.lat, b.lon, b.lat),
  };
}

export function sampleDistanceAt(
  entry: AnimatedVehicle,
  patternMap: Map<string, PatternPoint[]>,
  nowMs: number
): number | null {
  const { state, receivedAtMs, baseDistM, blendOffsetM } = entry;
  const pts = patternMap.get(state.pattern_id);
  if (!pts || pts.length < 2 || baseDistM === null) return null;

  const elapsedSec = Math.min(12, Math.max(0, (nowMs - receivedAtMs) / 1000));
  const decayedBlend = blendOffsetM !== 0 ? blendOffsetM * Math.exp(-elapsedSec / 0.3) : 0;
  const advance =
    state.status === 'STOPPED_AT' || state.speed_mps <= 0.05 ? 0 : state.speed_mps * elapsedSec;
  const maxDist = pts[pts.length - 1].cum_dist_m;

  return Math.max(0, Math.min(maxDist, baseDistM + advance + decayedBlend));
}

export function createAnimatedEntry(
  v: VehicleState,
  patternMap: Map<string, PatternPoint[]>,
  nowMs: number,
  prevEntry?: AnimatedVehicle
): AnimatedVehicle {
  const pts = patternMap.get(v.pattern_id);
  const baseDistM =
    typeof v.dist_m === 'number' && Number.isFinite(v.dist_m)
      ? v.dist_m
      : pts
      ? projectDistOnPattern(v.lon, v.lat, pts)
      : null;

  let blendOffsetM = 0;
  if (
    prevEntry &&
    prevEntry.state.pattern_id === v.pattern_id &&
    baseDistM !== null &&
    pts &&
    pts.length >= 2
  ) {
    const prevDist = sampleDistanceAt(prevEntry, patternMap, nowMs);
    if (prevDist !== null) {
      const diff = prevDist - baseDistM;
      if (Math.abs(diff) < 150) blendOffsetM = diff;
    }
  }

  return {
    state: v,
    receivedAtMs: nowMs,
    baseDistM,
    blendOffsetM,
  };
}

export function samplePositionAt(
  entry: AnimatedVehicle,
  patternMap: Map<string, PatternPoint[]>,
  nowMs: number
): { lon: number; lat: number; bearing: number; distM: number | null } {
  const { state } = entry;
  const pts = patternMap.get(state.pattern_id);
  const distM = sampleDistanceAt(entry, patternMap, nowMs);

  if (!pts || pts.length < 2 || distM === null) {
    return { lon: state.lon, lat: state.lat, bearing: state.bearing, distM: null };
  }

  const pt = pointAtDistance(pts, distM);
  return { lon: pt.lon, lat: pt.lat, bearing: pt.bearing, distM };
}

function applyLateralOffset(coords: [number, number][], lateralOffsetM: number): [number, number][] {
  if (lateralOffsetM === 0 || coords.length < 2) return coords;
  const out: [number, number][] = [];
  for (let i = 0; i < coords.length; i++) {
    const prev = coords[Math.max(0, i - 1)];
    const next = coords[Math.min(coords.length - 1, i + 1)];
    const midLat = 0.5 * (prev[1] + next[1]);
    const mPerDegLon = M_PER_DEG_LAT * Math.max(0.01, Math.cos(midLat * DEG_TO_RAD));
    const dx = (next[0] - prev[0]) * mPerDegLon;
    const dy = (next[1] - prev[1]) * M_PER_DEG_LAT;
    const len = Math.hypot(dx, dy);
    if (len < 1e-6) {
      out.push(coords[i]);
      continue;
    }
    const nx = -dy / len;
    const ny = dx / len;
    const curMPerDegLon = M_PER_DEG_LAT * Math.max(0.01, Math.cos(coords[i][1] * DEG_TO_RAD));
    out.push([
      coords[i][0] + (nx * lateralOffsetM) / curMPerDegLon,
      coords[i][1] + (ny * lateralOffsetM) / M_PER_DEG_LAT,
    ]);
  }
  return out;
}

export function slicePatternSegment(
  pts: PatternPoint[],
  rearDistM: number,
  frontDistM: number,
  lateralOffsetM = 0
): [number, number][] {
  const maxDist = pts[pts.length - 1].cum_dist_m;
  const aDist = Math.max(0, Math.min(maxDist, rearDistM));
  const bDist = Math.max(0, Math.min(maxDist, frontDistM));
  if (bDist <= aDist + 0.05) return [];

  const coords: [number, number][] = [];
  const startPt = pointAtDistance(pts, aDist);
  coords.push([startPt.lon, startPt.lat]);

  // Cumulative distances are sorted. Visit only vertices inside this car.
  for (let i = findSegmentIndex(pts, aDist) + 1; i < pts.length; i++) {
    const d = pts[i].cum_dist_m;
    if (d >= bDist - 0.05) break;
    if (d > aDist + 0.05) coords.push([pts[i].lon, pts[i].lat]);
  }

  const endPt = pointAtDistance(pts, bDist);
  coords.push([endPt.lon, endPt.lat]);

  return lateralOffsetM !== 0 ? applyLateralOffset(coords, lateralOffsetM) : coords;
}

export function buildTrainCarFeatures(
  headDistM: number,
  patternPts: PatternPoint[],
  carCount: number,
  carLengthM: number,
  gapM = 3.5,
  lateralOffsetM = 0,
  zoom = 14,
  baseProps: Record<string, string | number | boolean> = {}
): {
  carFeatures: GeoJSON.Feature<GeoJSON.LineString>[];
  labelPoint: [number, number] | null;
} {
  if (patternPts.length < 2 || carCount < 1) {
    return { carFeatures: [], labelPoint: null };
  }

  const totalTrackLen = patternPts[patternPts.length - 1].cum_dist_m;
  // Minimum pixel legibility so cars & gaps remain visible at city/corridor zoom levels
  const metersPerPx = 77_800 / Math.pow(2, Math.max(9, Math.min(20, zoom)));
  let visualCarLenM = Math.max(carLengthM, 6.0 * metersPerPx);
  let visualGapM = Math.max(gapM, 2.4 * metersPerPx);

  let totalVisualM = carCount * visualCarLenM + Math.max(0, carCount - 1) * visualGapM;
  const maxTrainLenM = totalTrackLen * 0.45;
  if (totalVisualM > maxTrainLenM && totalVisualM > 0) {
    const scale = maxTrainLenM / totalVisualM;
    visualCarLenM *= scale;
    visualGapM *= scale;
    totalVisualM = maxTrainLenM;
  }

  // Keep full consist on-track near origin terminal
  const effectiveHead = Math.min(totalTrackLen, Math.max(headDistM, totalVisualM));
  const carFeatures: GeoJSON.Feature<GeoJSON.LineString>[] = [];

  for (let carIdx = 0; carIdx < carCount; carIdx++) {
    const carFront = effectiveHead - carIdx * (visualCarLenM + visualGapM);
    const carRear = carFront - visualCarLenM;
    const coords = slicePatternSegment(patternPts, carRear, carFront, lateralOffsetM);
    if (coords.length < 2) continue;

    carFeatures.push({
      type: 'Feature',
      properties: { ...baseProps, car_index: carIdx },
      geometry: { type: 'LineString', coordinates: coords },
    });
  }

  const midDist = Math.max(0, effectiveHead - totalVisualM * 0.35);
  const midPt = pointAtDistance(patternPts, midDist);
  const labelPoint: [number, number] = lateralOffsetM
    ? applyLateralOffset(
        [
          [midPt.lon, midPt.lat],
          [midPt.lon + 0.0001 * Math.sin(midPt.bearing * DEG_TO_RAD), midPt.lat + 0.0001 * Math.cos(midPt.bearing * DEG_TO_RAD)],
        ],
        lateralOffsetM
      )[0]
    : [midPt.lon, midPt.lat];

  return { carFeatures, labelPoint };
}

export function haversineDistanceM(
  aLon: number,
  aLat: number,
  bLon: number,
  bLat: number
): number {
  const lat1 = aLat * DEG_TO_RAD;
  const lat2 = bLat * DEG_TO_RAD;
  const dLat = (bLat - aLat) * DEG_TO_RAD;
  const dLon = (bLon - aLon) * DEG_TO_RAD;
  const sinDLat = Math.sin(dLat / 2);
  const sinDLon = Math.sin(dLon / 2);
  const h = sinDLat * sinDLat + Math.cos(lat1) * Math.cos(lat2) * sinDLon * sinDLon;
  return 2 * EARTH_M * Math.atan2(Math.sqrt(Math.min(1, h)), Math.sqrt(Math.max(0, 1 - h)));
}

export function buildFovConePolygon(
  lon: number,
  lat: number,
  bearingDeg: number,
  radiusM = 140,
  spreadDeg = 56,
  steps = 7
): [number, number][] {
  const mPerDegLat = M_PER_DEG_LAT;
  const mPerDegLon = mPerDegLat * Math.max(0.01, Math.cos(lat * DEG_TO_RAD));
  const halfSpread = spreadDeg / 2;
  const ring: [number, number][] = [[lon, lat]];

  const segs = Math.max(2, steps);
  for (let i = 0; i <= segs; i++) {
    const thetaRad = (bearingDeg - halfSpread + (spreadDeg * i) / segs) * DEG_TO_RAD;
    const dEast = radiusM * Math.sin(thetaRad);
    const dNorth = radiusM * Math.cos(thetaRad);
    ring.push([lon + dEast / mPerDegLon, lat + dNorth / mPerDegLat]);
  }
  ring.push([lon, lat]);
  return ring;
}

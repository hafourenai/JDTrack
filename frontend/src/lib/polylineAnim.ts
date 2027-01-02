import type { ExpressionSpecification } from 'maplibre-gl';
import type { PatternPoint, VehicleState } from '@/types/transit';

export interface AnimatedVehicle {
  state: VehicleState;
  receivedAtMs: number;
  baseDistM: number | null;
  distance: number | null;
  lon: number;
  lat: number;
  bearing: number;
  lastMs: number;
  interval: number;
  history?: [number, number][];
  sampledAt?: number;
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

export function frameSeconds(ms: number) {
  return Math.max(0, Math.min(0.05, ms / 1000));
}

export function turn(from: number, to: number, fraction: number) {
  return (from + ((to - from + 540) % 360 - 180) * fraction + 360) % 360;
}

export function createAnimatedEntry(
  v: VehicleState, patterns: Map<string, PatternPoint[]>, now: number, previous?: AnimatedVehicle
): AnimatedVehicle {
  const prev = previous?.state.pattern_id === v.pattern_id ? previous : undefined;
  if (prev && Date.parse(v.updated_at) < Date.parse(prev.state.updated_at)) return { ...prev, history: undefined, sampledAt: undefined };
  const continuous = prev && now - prev.receivedAtMs < 12_000 &&
    prev.state.route_id === v.route_id && prev.state.source === v.source &&
    haversineDistanceM(prev.state.lon, prev.state.lat, v.lon, v.lat) <= 250;
  const pts = patterns.get(v.pattern_id);
  const baseDistM = typeof v.dist_m === 'number' && Number.isFinite(v.dist_m)
    ? v.dist_m : pts ? projectDistOnPattern(v.lon, v.lat, pts) : null;
  const distance = prev?.distance ?? baseDistM;
  const pos = pts && pts.length > 1 && distance !== null ? pointAtDistance(pts, distance) : v;
  return {
    history: continuous ? prev.history : undefined, sampledAt: continuous ? prev.sampledAt : undefined,
    state: v, receivedAtMs: now, baseDistM, distance, lastMs: now,
    lon: prev?.lon ?? pos.lon, lat: prev?.lat ?? pos.lat, bearing: prev?.bearing ?? pos.bearing,
    interval: prev ? Math.max(0.25, Math.min(5, (now - prev.receivedAtMs) / 1000)) : 1,
  };
}

// Keep the displayed pose across packets. Match feed velocity and bleed off
// position error over one reporting interval, limiting catch-up after a stall.
export function advanceVehicle(a: AnimatedVehicle, pts: PatternPoint[] | undefined, now: number, reduce: boolean) {
  const dt = frameSeconds(now - a.lastMs);
  a.lastMs = Math.max(now, a.lastMs);
  const fraction = reduce ? 1 : 1 - Math.exp(-4 * dt / a.interval);
  const v = a.state;
  const age = Math.max(0, (now - a.receivedAtMs) / 1000);
  let moving = false;
  let target = v.bearing;
  if (pts && pts.length > 1 && a.distance !== null && a.baseDistM !== null) {
    const end = pts[pts.length - 1].cum_dist_m;
    const speed = v.status === 'STOPPED_AT' || v.speed_mps <= 0.05 ? 0 : v.speed_mps;
    const goal = Math.min(end, a.baseDistM + speed * Math.min(age, 12));
    const lead = age < 12 ? speed * dt : 0;
    const step = lead + (goal - a.distance - lead) * fraction;
    // Small negative corrections slow the vehicle until the feed catches up.
    // Large resets (a new trip) and confirmed stops must eventually converge.
    const floor = speed && goal >= a.distance - 30 ? 0 : -40 * dt;
    a.distance = reduce ? a.baseDistM : Math.max(0, Math.min(end,
      a.distance + Math.max(floor, Math.min((speed + 40) * dt, step))));
    const pos = pointAtDistance(pts, a.distance);
    a.lon = pos.lon;
    a.lat = pos.lat;
    target = pos.bearing;
    moving = (speed > 0 && age < 12 && a.distance < end) ||
      (Math.abs(goal - a.distance) > 0.02 && (goal > a.distance || floor < 0));
  } else {
    // Unmatched GPS fixes ease toward the new coordinates without overshoot.
    a.lon += (v.lon - a.lon) * fraction;
    a.lat += (v.lat - a.lat) * fraction;
    moving = Math.abs(v.lon - a.lon) + Math.abs(v.lat - a.lat) > 1e-7;
  }
  a.bearing = turn(a.bearing, target, fraction);
  return !reduce && moving;
}

export function slicePatternSegment(
  pts: PatternPoint[],
  rearDistM: number,
  frontDistM: number
): [number, number][] {
  const maxDist = pts[pts.length - 1].cum_dist_m;
  const aDist = Math.max(0, Math.min(maxDist, rearDistM));
  const bDist = Math.max(0, Math.min(maxDist, frontDistM));
  if (bDist <= aDist + 0.05) return [];

  const coords: [number, number][] = [];
  const startPt = pointAtDistance(pts, aDist);
  coords.push([startPt.lon, startPt.lat]);

  // Cumulative distances are sorted. Visit only vertices inside the capsule.
  for (let i = findSegmentIndex(pts, aDist) + 1; i < pts.length; i++) {
    const d = pts[i].cum_dist_m;
    if (d >= bDist - 0.05) break;
    if (d > aDist + 0.05) coords.push([pts[i].lon, pts[i].lat]);
  }

  const endPt = pointAtDistance(pts, bDist);
  coords.push([endPt.lon, endPt.lat]);

  return coords;
}

export function trainExtent(
  head: number, pts: PatternPoint[], meters: number, zoom: number,
  pixelBounds: readonly [number, number] = [15, 54],
) {
  const end = pts[pts.length - 1].cum_dist_m;
  const scale = 77_800 / 2 ** zoom;
  const length = Math.min(end / 2, Math.max(pixelBounds[0] * scale, Math.min(meters, pixelBounds[1] * scale)));
  // Ease the rear out of the origin instead of parking the whole marker
  // until its head has travelled a full visual length.
  const rear = Math.max(head / 3, head - length);
  return { rear, front: rear + length };
}

export const trainWidth = (width: number): ExpressionSpecification =>
  ['case', ['==', ['get', 'train_style'], 'lrtj'], width * 0.8, width];
export const trainRoof: ExpressionSpecification =
  ['match', ['get', 'train_style'], 'lrtj','#fff4e6','lrt','#ffedd0','airport','#caecff','mrt','#dceeff','#dce2e8'];

export function trainFormation(
  head: number, pts: PatternPoint[],
  formation: Pick<VehicleState, 'car_count' | 'car_count_verified' | 'car_length_m'> & Partial<Pick<VehicleState, 'route_id'>>,
  zoom: number,
) {
  const style = formation.route_id?.startsWith('LRTJ:') ? 'lrtj'
    : formation.route_id?.startsWith('MRT:') ? 'mrt'
    : formation.route_id?.startsWith('LRT:') ? 'lrt'
    : formation.route_id==='KRL:BASOETTA' ? 'airport' : 'commuter';
  const raw = formation.car_count;
  const confirmedCount = formation.car_count_verified === true && typeof raw === 'number' &&
    Number.isInteger(raw) && raw >= 1 && raw <= 20 ? raw : null;
  // Service-type illustration, not a verified trip assignment. LRT Jakarta's
  // rolling-stock specification defines one articulated LRV as two 15m cars:
  // https://www.demo.lrtjakarta.co.id/modules/laporan/file/5c11e6b1703ac.pdf
  // The 28 Dec 2026 DKI release still lists 270 passengers per trainset:
  // https://www.jakarta.go.id/siaran-pers/7354-SP-HMS-12-2026
  const count = confirmedCount ?? (style === 'lrtj' ? 2 : null);
  const scale = 77_800 / 2 ** zoom;
  const detailed = count !== null && zoom >= 13.5;
  const met = formation.car_length_m;
  const carriageMeters = style === 'lrtj' && confirmedCount === null ? 15
    : typeof met === 'number' && Number.isFinite(met) && met > 0 ? met : 20;
  // Unknown formations use a readable, stylized silhouette, not an inferred length in meters.
  const lengthFactor = style === 'mrt' ? 0.76 : style === 'lrt' ? 0.66 : 1;
  const neutralPixels = (Math.max(28, Math.min(56, 28 + (zoom - 11) * 6.4))
    + Math.max(0, Math.min(124, (zoom - 16) * 42))) * lengthFactor;
  const detailScale = Math.max(1, Math.min(2.2, 1 + (zoom - 16) * 0.4));
  const bounds: readonly [number, number] = count === null
    ? [neutralPixels, neutralPixels] : style === 'lrtj'
      ? detailed ? [10 * count * detailScale, 15 * count * detailScale] : [8 * count, 11 * count]
      : detailed ? [6.8 * count * detailScale, 11 * count * detailScale] : [2.5 * count, 4 * count];
  const meters = count === null ? neutralPixels * scale : count * carriageMeters;
  const {rear, front} = trainExtent(head, pts, meters, zoom, bounds);
  const coordinates = slicePatternSegment(pts, rear, front);

  const cars: [number, number][][] = [];
  if (detailed && count !== null) {
    const width = (front - rear) / count;
    // Keep coupler gaps legible rather than drawing tiny false subdivisions.
    if (width >= 4.5 * scale) {
      const gap = width * 0.10;
      for (let i = 0; i < count; i++) {
        const car = slicePatternSegment(pts, rear + i * width + gap, rear + (i + 1) * width - gap);
        if (car.length >= 2) cars.push(car);
      }
    }
  }
  return {rear, front, coordinates, style, cars: count !== null && cars.length === count ? cars : []};
}

export function trainRoofDetails(
  pts: PatternPoint[],
  formation: ReturnType<typeof trainFormation>,
  zoom: number,
) {
  const { rear, front, cars } = formation;
  const scale = 77_800 / 2 ** zoom;
  const length = front - rear;
  const units = cars.length || 1;
  const unit = length / units;
  const details: { kind: 'windscreen' | 'vent' | 'headlight'; coordinates: [number, number][] }[] = [];
  const add = (kind: 'windscreen' | 'vent' | 'headlight', start: number, end: number) => {
    const coordinates = slicePatternSegment(pts, start, end);
    if (coordinates.length >= 2) details.push({ kind, coordinates });
  };
  if (zoom < 11.5 || length < 12 * scale) return details;
  const detailScale = Math.max(1, Math.min(2.2, 1 + (zoom - 16) * 0.4));
  const noseGap = cars.length ? unit * 0.1 : 0;
  const nose = front - noseGap - Math.min(2.3 * detailScale * scale, unit * 0.15);
  const glass = Math.min(4.5 * detailScale * scale, unit * 0.37);
  add('windscreen', nose - glass, nose);
  if (zoom >= 17) {
    const lampStart = nose + Math.min(detailScale * scale, unit * 0.03);
    const lampEnd = Math.min(front - noseGap, lampStart + detailScale * scale);
    add('headlight', lampStart, lampEnd);
  }
  if (zoom < 13.2) return details;
  if (!cars.length) {
    // Roof equipment on the symbolic silhouette does not encode carriage count.
    for (const fraction of zoom>=17 ? [0.1,0.34,0.57,0.8] : [0.30, 0.60]) {
      const center = rear + length * fraction;
      const half = Math.min(3.2 * detailScale * scale, length * 0.07);
      add('vent', center - half, center + half);
    }
  } else if (unit >= 7 * scale) {
    for (let i = 0; i < units; i++) {
      const center = rear + unit * (i + (i === units - 1 ? 0.25 : 0.43));
      const half = Math.min(1.7 * detailScale * scale, unit * (i === units - 1 ? 0.10 : 0.13));
      add('vent', center - half, center + half);
    }
  }
  return details;
}

// The body uses projected metres and MapLibre paints use CSS pixels.
// Apply the same exponential scale to both, anchored at the close view.
const zoomBase=1.26;
export const trainScale=(zoom:number)=>zoomBase**(Math.max(8,zoom)-18.5);
export function railSize(at16:number,at19:number,mode=true):ExpressionSpecification {
  const size=(px:number)=>mode?trainWidth(px):px;
  const close=(at16+5*at19)/6;
  return ['interpolate',['exponential',zoomBase],['zoom'],
    8,size(close*trainScale(8)),18.5,size(close),19,size(at19)];
}

// Keep the same carriage, glazing and roof geometry at every map scale.
// A distant marker spans far more track than a train. Use the local heading
// around its actual position, then blend back onto the rails as we zoom in.
export function trainDrawing(head:number, pts:PatternPoint[],
  vehicle:Parameters<typeof trainFormation>[2], zoom:number) {
  if (zoom>=18.5) {
    const shape=trainFormation(head,pts,vehicle,zoom);
    return {...shape,details:trainRoofDetails(pts,shape,zoom)};
  }
  const anchor=pointAtDistance(pts,head);
  const angle=anchor.bearing*DEG_TO_RAD;
  const blend=Math.min(1,Math.max(0,(zoom-16)/2.5));
  const metersPerPixel=77800/2**zoom;
  const unit=77800/2**18.5;
  const axis=[{lon:0,lat:0,cum_dist_m:0},{lon:1,lat:0,cum_dist_m:1000}];
  const shape=trainFormation(500,axis,vehicle,18.5);
  const details=trainRoofDetails(axis,shape,18.5);
  const end=pts[pts.length-1].cum_dist_m;
  const span=shape.front-shape.rear;
  const length=span/unit*trainScale(zoom)*metersPerPixel;
  const rear=Math.max(head/3,head-length);
  const factor=length/span;
  const cos=Math.cos(anchor.lat*DEG_TO_RAD);
  const dx=Math.sin(angle)/(M_PER_DEG_LAT*cos), dy=Math.cos(angle)/M_PER_DEG_LAT;
  function project(coords:[number,number][]) {
    const result:[number,number][]=[];
    const from=(coords[0][0]*1000-shape.rear)*factor;
    const to=(coords[coords.length-1][0]*1000-shape.rear)*factor;
    const add=(s:number)=>{
      const delta=s-length/2;
      const x=anchor.lon+delta*dx,y=anchor.lat+delta*dy;
      if(!blend) { result.push([x,y]); return; }
      const rail=pointAtDistance(pts,Math.min(end,rear+s));
      result.push([x+(rail.lon-x)*blend,y+(rail.lat-y)*blend]);
    };
    add(from);
    if(blend) for(let i=findSegmentIndex(pts,rear+from)+1;i<pts.length;i++){
      const s=pts[i].cum_dist_m-rear;
      if(s>=to) break;
      if(s>from) add(s);
    }
    add(to);
    return result;
  }
  return {style:shape.style,rear,front:rear+length,coordinates:project(shape.coordinates),
    cars:shape.cars.map(project),details:details.map(d=>({...d,coordinates:project(d.coordinates)}))};
}

export function trainSegment(head: number, pts: PatternPoint[], meters: number, zoom: number) {
  const { rear, front } = trainExtent(head, pts, meters, zoom);
  return slicePatternSegment(pts, rear, front);
}

export function railWake(rear: number, pts: PatternPoint[], step: number) {
  return [0, 1, 2].map(i => slicePatternSegment(pts, rear - (i + 1) * step, rear - i * step));
}

// Keep six chronological samples. Reuse the array across packets.
export function sampleBus(history: [number, number][], point: [number, number]) {
  const last = history[history.length - 1];
  if (last && haversineDistanceM(...last, ...point) > 250) history.length = 0;
  if (history.length === 6) history.shift();
  history.push(point);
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

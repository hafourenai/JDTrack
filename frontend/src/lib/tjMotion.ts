import type {PatternItem, RouteItem, TjWindow} from '@/types/transit';
import {pointAtDistance} from './polylineAnim';

export const TJ_LABEL = 'Simulasi berdasarkan interval resmi TJ';
export const TJ_CAP = 320;
type Band = {start: number; end: number; window: TjWindow};
type Track = {
  route: RouteItem; path: PatternItem; destination: string; bands: Band[];
  duration: number; bounds: number[]; offsets: [number,number][];
};
export type Bus = {
  key: string; track: Track; start: number; interval: number; window: TjWindow; rank: number;
};
export type View = {west: number; east: number; north: number; south: number};

function clock(s: string) {
  if (!/^\d{1,2}:[0-5]\d:[0-5]\d$/.test(s)) return NaN;
  const [h,m,sec] = s.split(':').map(Number);
  return h*3600 + m*60 + sec;
}

function hash(key: string) {
  let n = 2166136261;
  for (let i = 0; i < key.length; i++) n = Math.imul(n ^ key.charCodeAt(i), 16777619);
  return n >>> 0;
}

export function compileTJ(routes: RouteItem[], paths: PatternItem[]) {
  const lookup = new Map(paths.map(p => [p.pattern_id,p]));
  const tracks: Track[] = [];
  for (const route of routes) for (const variant of route.tj?.variants ?? []) {
    const path = lookup.get(variant.pattern);
    const offsets = path?.tj_offsets;
    if (!path || path.route_id !== route.route_id || !path.pattern_id.startsWith('TJ:static:') ||
        !offsets || offsets.length < 2 || offsets.length !== path.stops?.length ||
        path.points.length < 2 || offsets[0][1] !== 0) continue;
    const refs = path.stops;
    const duration = offsets[offsets.length-1][0];
    if (!(duration > 0 && duration <= 86400) || offsets.some(([a,d],i) =>
      !Number.isFinite(a+d) || d < a || (i && (a <= offsets[i-1][1] ||
      !(refs[i].stop_dist_m > refs[i-1].stop_dist_m) ||
      refs[i].stop_dist_m-refs[i-1].stop_dist_m > 20*(a-offsets[i-1][1]))))) continue;
    const bounds = [Infinity,Infinity,-Infinity,-Infinity];
    let valid = true;
    for (const {lon,lat} of path.points) {
      if (!(lon > 106.3 && lon < 107.5 && lat > -7 && lat < -5.7)) valid = false;
      bounds[0]=Math.min(bounds[0],lon); bounds[1]=Math.min(bounds[1],lat);
      bounds[2]=Math.max(bounds[2],lon); bounds[3]=Math.max(bounds[3],lat);
    }
    const bands = variant.windows.map(window => ({start:clock(window.start),end:clock(window.end),window}))
      .sort((a,b) => a.start-b.start);
    if (!valid || !bands.length || bands.some(({start,end,window:w},i) =>
      !(start < end && end <= 172800 && Number.isInteger(w.seconds) && w.seconds >= 60) ||
      (i > 0 && start < bands[i-1].end))) continue;
    tracks.push({route,path,offsets,duration,bounds,bands,destination:variant.destination});
  }
  return tracks;
}

// Use continuous epoch seconds for motion, but WIB midnight for service masks.
// Include earlier service days for GTFS hours >=24 and journeys still underway.
export function instances(tracks: Track[], now: number, view: View, selected: string | null, mode: string) {
  const midnight = Math.floor((now + 25200)/86400)*86400 - 25200;
  const buses = new Map<string,Bus>();
  for (let back=0; back<=2; back++) {
    const origin = midnight-back*86400;
    const day = new Date((origin+25200)*1000);
    const date = day.toISOString().slice(0,10).replaceAll('-','');
    const bit = 1 << ((day.getUTCDay()+6)%7);
    for (const track of tracks) {
      const {route,path,bounds,duration} = track;
      if (selected ? selected !== route.route_id :
        mode !== 'Semua' && mode !== 'TransJakarta' && mode !== route.mode) continue;
      if (bounds[0]>view.east || bounds[2]<view.west || bounds[1]>view.north || bounds[3]<view.south) continue;
      for (const {start,end,window:w} of track.bands) {
        if (now < origin+start || now >= origin+end+duration || date<w.since || date>w.until || !(w.days & bit)) continue;
        // Stable phase spreads approximate services without claiming a timetable.
        const first = origin+start+(w.exact ? 0 : hash(path.pattern_id+date+start) % Math.min(w.seconds,end-start));
        const index = Math.max(0,Math.floor((now-duration-first)/w.seconds)+1);
        for (let t=first+index*w.seconds; t<=now && t<origin+end; t+=w.seconds) {
          const key = path.pattern_id+'@'+t;
          buses.set(key,{key,track,start:t,interval:w.seconds,window:w,rank:hash(key)});
        }
      }
    }
  }
  return [...buses.values()].sort((a,b)=>a.rank-b.rank);
}

export function sampleTJ(bus: Bus, now: number) {
  const elapsed = now-bus.start;
  const {path,offsets,duration} = bus.track;
  if (elapsed<0 || elapsed>=duration) return null;
  let lo=0, hi=offsets.length-1;
  while (hi-lo>1) {
    const mid=(lo+hi)>>1;
    if (elapsed>=offsets[mid][0]) lo=mid;
    else hi=mid;
  }
  const refs=path.stops!;
  const stopped=elapsed<offsets[lo][1];
  const u=Math.max(0,(elapsed-offsets[lo][1])/(offsets[hi][0]-offsets[lo][1]));
  const ramp=Math.min(0.1, 4/(offsets[hi][0]-offsets[lo][1]));
  const fraction=u<ramp ? u*u/(2*ramp*(1-ramp)) :
    u>1-ramp ? 1-(1-u)**2/(2*ramp*(1-ramp)) : (u-ramp/2)/(1-ramp);
  const distance=refs[lo].stop_dist_m+fraction*(refs[hi].stop_dist_m-refs[lo].stop_dist_m);
  return {...pointAtDistance(path.points,distance),distance,stopped,index:stopped?lo:hi,stop:refs[stopped?lo:hi].stop_id};
}

export function visibleTJ(buses: Bus[], now: number, view: View, focus?: string) {
  const result = [];
  for (const bus of buses) {
    if (result.length >= TJ_CAP && bus.key !== focus) continue;
    const pos=sampleTJ(bus,now);
    if (!pos || pos.lon<view.west || pos.lon>view.east || pos.lat<view.south || pos.lat>view.north) continue;
    if (result.length >= TJ_CAP) result.pop();
    result.push({bus,pos});
    if (result.length===TJ_CAP && !focus) break;
  }
  return result;
}

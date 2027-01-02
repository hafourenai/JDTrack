import {useEffect, useMemo, type MutableRefObject} from 'react';
import maplibregl, {type Map as TransitMap, type GeoJSONSource} from 'maplibre-gl';
import type {PatternItem, RouteItem, StopItem} from '@/types/transit';
import {compileTJ, instances, visibleTJ, TJ_LABEL, type Bus} from '@/lib/tjMotion';

const layer = 'tj-motion';

export function installTJ(map: TransitMap) {
  if (map.getSource(layer)) return;
  map.addSource(layer,{type:'geojson',data:{type:'FeatureCollection',features:[]}});
  map.addLayer({id:layer,type:'circle',source:layer,paint:{
    'circle-color':'#00675f','circle-stroke-color':'#baffef','circle-stroke-width':1.5,
    'circle-radius':['interpolate',['linear'],['zoom'],9,4,14,9]
  }});
  map.addLayer({id:layer+'-label',type:'symbol',source:layer,minzoom:11,layout:{
    'text-field':['get','label'],'text-font':['Noto Sans Regular'],'text-size':11,
    'text-offset':[0,1.5]
  },paint:{'text-color':'#004c4a','text-halo-color':'#fff','text-halo-width':2}});
}

export function useTjMotion(ref: MutableRefObject<TransitMap|null>, routes: RouteItem[],
  paths: PatternItem[], stops: StopItem[], selected: string|null, mode: string,
  enabled: boolean, count: (n:number)=>void) {
  const tracks = useMemo(()=>compileTJ(routes,paths),[routes,paths]);
  useEffect(()=>{
    const map = ref.current;
    count(0);
    if (!map || !enabled || !tracks.length) return;
    const names = new Map(stops.map(s=>[s.stop_id,s.name]));
    let buses: Bus[] = [];
    let second = -1;
    let focus: string|undefined;
    let popup: maplibregl.Popup|undefined;
    let previous = '';
    const refresh = () => { second = -1; };
    const tick = () => {
      const source = map.getSource(layer) as GeoJSONSource|undefined;
      if (!source || document.hidden || !source.loaded()) return;
      const now = Date.now()/1000;
      const b = map.getBounds();
      const view = {west:b.getWest(),east:b.getEast(),north:b.getNorth(),south:b.getSouth()};
      if (second !== Math.floor(now)) {
        buses = instances(tracks,now,view,selected,mode);
        second = Math.floor(now);
      }
      const rows = visibleTJ(buses,now,view,focus);
      count(rows.length);
      source.setData({type:'FeatureCollection',features:rows.map(({bus,pos})=>({
        type:'Feature',geometry:{type:'Point',coordinates:[pos.lon,pos.lat]},
        properties:{key:bus.key,label:'Sim TJ '+bus.track.route.short_name}
      }))});
      if (!focus) return;
      const row = rows.find(r=>r.bus.key===focus);
      if (!row) { popup?.remove(); focus=undefined; return; }
      const {bus,pos} = row;
      const spacing = bus.interval%60 ? bus.interval+' detik' : bus.interval/60+' menit';
      const label = 'TJ '+bus.track.route.short_name+' ke '+bus.track.destination+
        ' | '+TJ_LABEL+' | Sekitar '+spacing+' | '+(pos.stopped?'Di ':'Menuju ')+(names.get(pos.stop)??'halte berikut');
      if (!popup) {
        popup = new maplibregl.Popup({closeOnClick:false,offset:12})
          .setLngLat([pos.lon,pos.lat]).setText(label).addTo(map);
        popup.on('close',()=>{ focus=undefined; popup=undefined; });
      }
      if (previous!==label) popup.setText(label);
      previous=label;
      popup.setLngLat([pos.lon,pos.lat]);
    };
    const click = (e: maplibregl.MapLayerMouseEvent) => {
      focus=e.features?.[0]?.properties.key;
      tick();
    };
    map.on('click',layer,click);
    map.on('moveend',refresh);
    map.on('style.load',refresh);
    const timer = window.setInterval(tick,window.matchMedia('(prefers-reduced-motion: reduce)').matches?2000:250);
    return ()=>{
      window.clearInterval(timer);
      map.off('click',layer,click);
      map.off('moveend',refresh);
      map.off('style.load',refresh);
      popup?.remove();
      if (ref.current===map) (map.getSource(layer) as GeoJSONSource|undefined)?.setData({type:'FeatureCollection',features:[]});
    };
  },[ref,tracks,stops,selected,mode,enabled,count]);
}

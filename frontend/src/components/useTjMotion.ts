import {useEffect, useMemo, type MutableRefObject} from 'react';
import maplibregl, {type Map as TransitMap, type GeoJSONSource} from 'maplibre-gl';
import type {PatternItem, RouteItem, StopItem} from '@/types/transit';
import {compileTJ, instances, visibleTJ, type Bus} from '@/lib/tjMotion';
import {busArt, ink, liveries, routePaint, routePlate} from '@/lib/vehicleArt';

const layer = 'tj-motion';
const clearData = ():GeoJSON.FeatureCollection=>({type:'FeatureCollection',features:[]});

export function installTJ(map: TransitMap) {
  if (map.getSource(layer)) return;
  for (const [i,color] of liveries.entries()) {
    for (const kind of ['brt','local']) {
      const key=kind+i;
      if (!map.hasImage(key)) map.addImage(key,busArt(color,kind==='brt'),{pixelRatio:2});
    }
  }
  map.addSource('tj-focus',{type:'geojson',data:clearData()});
  for(const outer of [true,false]) map.addLayer({
    id:outer?'tj-outline':'tj-line',source:'tj-focus',type:'line',
    filter:['==',['geometry-type'],'LineString'],
    layout:{'line-join':'round','line-cap':'round'},
    paint:{'line-width':outer?8:4.5,'line-color':outer?'#ffffff':['get','color']}
  });
  map.addLayer({id:'tj-halts',source:'tj-focus',type:'circle',filter:['==',['geometry-type'],'Point'],
    paint:{'circle-color':'white','circle-radius':['interpolate',['linear'],['zoom'],10,1.5,15,4],
      'circle-stroke-width':2,'circle-stroke-color':['get','color']}});
  map.addSource(layer,{type:'geojson',data:clearData()});
  map.addLayer({id:'tj-pointer',source:layer,type:'circle',filter:['==',['get','priority'],1],
    paint:{'circle-color':['get','color'],'circle-opacity':.22,'circle-stroke-color':['get','color'],
      'circle-stroke-width':2,'circle-radius':['interpolate',['linear'],['zoom'],11,9,13.9,11,15,26,19,88]}});
  // A wider transparent touch target lets small dots remain easy to pick.
  map.addLayer({id:'tj-dot',type:'circle',source:layer,maxzoom:14,paint:{
    'circle-radius':['interpolate',['linear'],['zoom'],9,2.3,13.9,3.7],
    'circle-color':['get','color'],'circle-opacity':['get','opacity'],
    'circle-stroke-color':'#ffffff','circle-stroke-width':1.1,
    'circle-stroke-opacity':['get','opacity']
  }});
  map.addLayer({id:'tj-hit',type:'circle',source:layer,maxzoom:14,
    paint:{'circle-radius':11,'circle-opacity':0}});
  map.addLayer({id:layer,type:'symbol',source:layer,minzoom:14,layout:{
    'icon-image':['get','icon'],
    'icon-size':['interpolate',['linear'],['zoom'],9,.095,12,.15,14,.23,16,.34,19,1],
    'icon-rotate':['get','bearing'],'icon-rotation-alignment':'map',
    'icon-allow-overlap':true,'icon-ignore-placement':true,'symbol-sort-key':['get','priority']
  },paint:{'icon-opacity':['get','opacity']}});
  map.addLayer({id:layer+'-label',type:'symbol',source:layer,minzoom:14,
    filter:['has','plate'],layout:{
      'icon-image':['get','plate'],'icon-padding':5,'icon-anchor':'bottom',
      'icon-offset':['interpolate',['linear'],['zoom'],13.5,['literal',[0,-16]],
        16,['literal',[0,-31]],19,['literal',[0,-89]]]
    }});
}

type Row=ReturnType<typeof visibleTJ>[number];
const time=(t:number)=>new Date((t+25200)*1000).toISOString().slice(11,16);

export function busCard({bus,pos}:Row,names:Map<string,string>,detail:boolean) {
  const {track,start,interval}=bus;
  const {route,path,offsets}=track;
  const refs=path.stops!;
  const color=routePaint(route);
  const name=(i:number)=>names.get(refs[i].stop_id)??refs[i].stop_id;
  const card=document.createElement('section');
  card.style.cssText='font:13px/1.45 system-ui;color:#14263c;background:white;border-radius:10px;padding:12px;width:min(254px,72vw);box-shadow:0 5px 20px #10263824';
  const line=(text:string,style='')=>{
    const el=document.createElement('div');
    el.textContent=text; el.style.cssText=style; card.append(el);
    return el;
  };
  const code=line(route.short_name,'display:inline-block;padding:3px 9px;border-radius:6px;font-weight:800;margin-right:8px');
  code.style.backgroundColor=color; code.style.color=ink(color);
  const id=route.short_name+'-'+bus.rank.toString(36).toUpperCase().padStart(7,'0');
  line('ID model '+id,'display:inline;font-size:10px;color:#506279');
  line(name(0)+' → '+(track.destination||name(refs.length-1)),'font-weight:700;font-size:14px;margin:9px 0');
  const next=pos.index;
  if(pos.stopped) line('Di '+name(next));
  const i=pos.stopped?next+1:next;
  line('Menuju '+name(i),'color:#526276');
  line('Prediksi tiba '+time(start+offsets[i][0])+' WIB','font-weight:700;margin-bottom:8px');
  const w=bus.window;
  const spacing=[Math.floor(interval/60)+' menit',interval%60?interval%60+' detik':''].join(' ').trim();
  line('Interval resmi TJ · '+spacing,'border-top:1px solid #e2e8f0;padding-top:7px;font-weight:600');
  line(w.start+' – '+w.end+' WIB','color:#51617b;font-variant-numeric:tabular-nums');
  if(detail) {
    const list=line('','overflow:auto;max-height:min(24vh,190px);margin-top:10px');
    list.tabIndex=0;
    list.setAttribute('aria-label','Urutan halte dan prediksi tiba WIB');
    for(const [j,ref] of refs.entries()) {
      const item=document.createElement('div');
      item.textContent=(j<i?'✓ ':time(start+offsets[j][0])+'  ')+name(j)+(ref.dropoff===false?' · naik saja':ref.pickup===false?' · turun saja':'');
      item.style.cssText='padding:5px 8px;font-size:12px;border-left:3px solid '+color+';'+
        (j<i?'color:#637182':j===i?'font-weight:700;background:#eef5fa':'');
      list.append(item);
    }
    list.dataset.index=String(i);
  }
  return card;
}
export function useTjMotion(ref: MutableRefObject<TransitMap|null>, routes: RouteItem[],
  paths: PatternItem[], stops: StopItem[], selected: string|null, mode: string,
  enabled: boolean, count: (n:number)=>void, setFocused:(on:boolean)=>void) {
  const tracks = useMemo(()=>compileTJ(routes,paths),[routes,paths]);
  useEffect(()=>{
    const map = ref.current;
    count(0);
    if (!map || !enabled || !tracks.length) return;
    const names = new Map(stops.map(s=>[s.stop_id,s.name]));
    let buses: Bus[] = [];
    let second = -1;
    let focus: string|undefined;
    let pinned=false;
    let popup: maplibregl.Popup|undefined;
    let previous = '';
    const data=(id:string,d:GeoJSON.FeatureCollection)=>{
      if(ref.current===map) (map.getSource(id) as GeoJSONSource|undefined)?.setData(d);
    };
    const reset=()=>{
      focus=undefined; previous='';
      if(pinned) {data('tj-focus',clearData()); setFocused(false);}
      pinned=false;
      popup=undefined;
    };
    const close=()=>{if(popup) popup.remove(); else reset();};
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
      const cells=new Map<string,{x:number;y:number}>();
      const zoom=map.getZoom();
      const size=zoom<11?28:zoom<13.5?23:zoom<16?40:zoom<18?54:82;
      const candidates=visibleTJ(buses,now,view,focus);
      // Reserve the selected vehicle's space before culling its neighbours.
      const priority=focus?candidates.findIndex(r=>r.bus.key===focus):-1;
      if(priority>0) candidates.unshift(...candidates.splice(priority,1));
      const rows = candidates.filter(({pos})=>{
        const p=map.project([pos.lon,pos.lat]);
        const x=Math.floor(p.x/size), y=Math.floor(p.y/size);
        for(let i=x-1;i<=x+1;i++) for(let j=y-1;j<=y+1;j++){
          const q=cells.get(i+','+j);
          if(q && (q.x-p.x)**2+(q.y-p.y)**2<size**2) return false;
        }
        cells.set(x+','+y,p); return true;
      });
      const row=focus?rows.find(r=>r.bus.key===focus):undefined;
      count(rows.length);
      source.setData({type:'FeatureCollection',features:rows.map(({bus,pos})=>{
        const r=bus.track.route;
        const color=routePaint(r);
        const n=liveries.indexOf(color);
        const muted=pinned && bus.track!==row?.bus.track;
        const plate=!muted && map.getZoom()>=14?'tj-code-'+r.short_name:undefined;
        if(plate && !map.hasImage(plate)) map.addImage(plate,routePlate(r),{pixelRatio:2});
        return {type:'Feature',geometry:{type:'Point',coordinates:[pos.lon,pos.lat]},
          properties:{key:bus.key,label:muted?'':r.short_name,
            icon:(r.tj?.category==='BRT'?'brt':'local')+n,bearing:pos.bearing,
            color,plate,priority:bus.key===focus?1:0,
            opacity:muted ? 0.25 : 1}};
      })});
      if (!focus) return;
      if (!row) { close(); return; }
      const {bus,pos}=row;
      const key=[focus,pinned,pos.index,pos.stopped].join(':');
      if(!popup) {
        popup=new maplibregl.Popup({closeOnClick:false,closeButton:pinned,offset:18,
          className:pinned?'tj-card':'tj-card tj-hover',maxWidth:'none',focusAfterOpen:false});
        popup.on('close',reset);
      }
      popup.setLngLat([pos.lon,pos.lat]);
      if(previous!==key) {
        const card=busCard(row,names,pinned);
        popup.setDOMContent(card);
        if(!popup.isOpen()) popup.addTo(map);
        if(pinned) {
          const button=popup.getElement().querySelector('button');
          button?.setAttribute('aria-label','Tutup rincian bus');
          if(!previous) button?.focus({preventScroll:true});
        }
        if(pinned) {
          const list=card.querySelector<HTMLElement>('[data-index]')!;
          list.scrollTop=Math.max(0,(Number(list.dataset.index)-1)*27);
          const {path,route}=bus.track;
          const properties={color:routePaint(route)};
          const points=new Map(stops.map(s=>[s.stop_id,s]));
          const overlay=clearData();
          overlay.features.push({type:'Feature',properties,geometry:{type:'LineString',
            coordinates:path.points.map(p=>[p.lon,p.lat])}});
          for(const s of path.stops!) {
            const pt=points.get(s.stop_id);
            if(pt) overlay.features.push({type:'Feature',properties,geometry:{type:'Point',coordinates:[pt.lon,pt.lat]}});
          }
          data('tj-focus',overlay);
          setFocused(true);
        }
        previous=key;
      }
      if(pinned) {
        const screen=map.project([pos.lon,pos.lat]);
        const el=popup.getElement();
        const narrow=container.clientWidth<=620;
        const clearance=zoom>=17?92:36;
        el.classList.toggle('tj-top',narrow && screen.y+clearance>container.clientHeight-86-el.offsetHeight);
        el.classList.toggle('tj-right',!narrow && screen.x<el.offsetWidth+clearance+12);
      }
    };
    const choose=(id:string,lock:boolean)=>{
      if(!id || (focus===id && pinned===lock)) return;
      close(); focus=id; pinned=lock; tick();
    };
    const click=(e:maplibregl.MapLayerMouseEvent)=>choose(e.features?.[0]?.properties.key,true);
    const hover=(e:maplibregl.MapLayerMouseEvent)=>{
      if(!pinned) choose(e.features?.[0]?.properties.key,false);
    };
    const leave=()=>{if(!pinned) close();};
    const container=map.getContainer();
    const keyboard=(e:KeyboardEvent)=>{
      if(e.key==='Escape') close();
      if(e.key==='Enter' && e.target===map.getCanvas()) {
        const canvas=map.getCanvas();
        const x=canvas.clientWidth/2,y=canvas.clientHeight/2;
        const [hit]=map.queryRenderedFeatures([[x-44,y-44],[x+44,y+44]],{layers:[layer,'tj-hit']});
        if(hit) choose(hit.properties.key,true);
      }
    };
    map.on('click',layer,click);
    map.on('click','tj-hit',click);
    map.on('click',layer+'-label',click);
    map.on('mousemove',layer,hover);
    map.on('mousemove','tj-hit',hover);
    map.on('mousemove',layer+'-label',hover);
    map.on('mouseleave',layer+'-label',leave);
    map.on('mouseleave',layer,leave);
    map.on('mouseleave','tj-hit',leave);
    container.addEventListener('keydown',keyboard);
    map.on('moveend',refresh);
    map.on('style.load',close);
    const timer = window.setInterval(tick,window.matchMedia('(prefers-reduced-motion: reduce)').matches?2000:250);
    return ()=>{
      window.clearInterval(timer);
      map.off('click',layer,click);
      map.off('click','tj-hit',click);
      map.off('click',layer+'-label',click);
      map.off('mousemove',layer,hover);
      map.off('mousemove','tj-hit',hover);
      map.off('mousemove',layer+'-label',hover);
      map.off('mouseleave',layer+'-label',leave);
      map.off('mouseleave',layer,leave);
      map.off('mouseleave','tj-hit',leave);
      container.removeEventListener('keydown',keyboard);
      map.off('moveend',refresh);
      map.off('style.load',close);
      close();
      data(layer,clearData());
    };
  },[ref,tracks,stops,selected,mode,enabled,count,setFocused]);
}

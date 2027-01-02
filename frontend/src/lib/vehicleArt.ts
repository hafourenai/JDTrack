import type {RouteItem} from '@/types/transit';

export const liveries = ['#1263c1','#087f86','#aa3d57','#6249ab','#17764f','#b75418',
  '#344d92','#a63482','#016a98','#724f38','#367329','#edbd31'];

export function routePaint(r: RouteItem) {
  const color = '#'+(r.color||'64748b').replace(/^#/,'');
  if (!r.tj) return color;
  const [red,green,blue] = rgb(color);
  if (red>200 && green>155 && blue<135 || ['P11','B41'].includes(r.short_name)) return liveries[11];
  let code = r.mode==='Feeder'?7:0;
  for (const c of r.short_name) code=(code*31+c.charCodeAt(0))>>>0;
  return liveries[code%11];
}

function rgb(color:string) {
  return [1,3,5].map(i=>parseInt(color.slice(i,i+2),16));
}

export function ink(color:string) {
  const [r,g,b]=rgb(color).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
  return r*.2126+g*.7152+b*.0722 > .179 ? '#000000' : '#ffffff';
}

export function badge(r:RouteItem) {
  const backgroundColor=routePaint(r);
  return {backgroundColor,color:ink(backgroundColor),boxShadow:'inset 0 0 0 1px #0f203333'};
}

export function routePlate(r:RouteItem) {
  const c=document.createElement('canvas');
  const font='700 22px system-ui';
  const g=c.getContext('2d')!;
  g.font=font;
  c.width=Math.ceil(g.measureText(r.short_name).width)+24;
  c.height=40;
  g.font=font;
  const color=routePaint(r);
  g.beginPath(); g.roundRect(2,2,c.width-4,36,11);
  g.fillStyle=color; g.fill();
  g.lineWidth=3; g.strokeStyle='#ffffff'; g.stroke();
  g.fillStyle=ink(color); g.textAlign='center'; g.textBaseline='middle';
  g.fillText(r.short_name,c.width/2,19);
  return g.getImageData(0,0,c.width,c.height);
}

// North-facing roof artwork. The joint is a service illustration, not a fleet assignment.
export function busArt(color:string, joint:boolean, compact:boolean) {
  const canvas=document.createElement('canvas');
  canvas.width=96; canvas.height=joint?336:242;
  const g=canvas.getContext('2d')!;
  g.scale(2,2);
  const h=canvas.height/2;
  const box=(x:number,y:number,w:number,d:number,r:number,c:string)=>{
    g.fillStyle=c; g.beginPath(); g.roundRect(x,y,w,d,r); g.fill();
  };
  const navy='#102741';
  g.shadowColor='#071e3659'; g.shadowBlur=5; g.shadowOffsetY=4;
  box(3,2,42,h-5,10,'white');
  g.shadowColor='transparent';
  box(5,4,38,h-9,8,navy);
  box(7,6,34,h-14,6,color);
  if (compact) {
    box(9,15,30,18,5,navy);
    box(13,42,22,h-66,4,'white');
    box(13,7,22,5,2,'white');
  } else {
    box(9,13,30,19,5,navy);
    box(12,15,24,4,2,'#6494ac');
    for (const x of [9,32]) {
      box(x,7,7,4,2,'#fffad7');
      box(x,h-13,7,4,2,'#ff6154');
    }
    for (const x of [1,40]) box(x,19,7,5,2,navy);
    box(11,35,26,h-51,4,'#e6eff7');
    box(13,36,20,h-54,3,'#fafcff');
    for(let y=39;y<h-24;y+=11) for(const x of [6,38]) box(x,y,4,9,1,navy);
    for(const y of [41,h-47]) {
      box(15,y+2,19,24,3,'#94a8ba');
      box(14,y,19,24,3,'#d3dfe9');
      for(let i=0;i<6;i++) box(17,y+3+i*3,13,1.5,0,'#648098');
    }
    if(joint) {
      box(4,76,40,18,2,navy);
      for(let i=0;i<5;i++) box(6,77+i*3.5,36,2,1,'#91a1b2');
    }
    box(11,h-21,26,4,1,navy);
  }
  if(compact){
    const mini=document.createElement('canvas');
    mini.width=20; mini.height=50;
    const ctx=mini.getContext('2d')!;
    ctx.imageSmoothingQuality='high';
    ctx.drawImage(canvas,0,0,20,50);
    return ctx.getImageData(0,0,20,50);
  }
  return g.getImageData(0,0,canvas.width,canvas.height);
}

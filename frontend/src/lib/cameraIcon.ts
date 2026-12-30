const colors = {
  online: ['#0F766E', '#0FB5A6'],
  offline: ['#DC2626', '#EF4444'],
  standby: ['#64748B', '#94A3B8'],
  starting: ['#B45309', '#F59E0B'],
  degraded: ['#856433', '#D2AE78'],
};

export function cameraIcon(status: string, streamState?: string) {
  if (streamState === 'starting') return 'camera-starting';
  return 'camera-' + (status === 'online' || status === 'offline' || status === 'standby'
    ? status : 'degraded');
}

export function registerCameras(map: import('maplibre-gl').Map, dark: boolean) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 48;
  const ctx = canvas.getContext('2d')!;
  ctx.scale(2,2);
  const surface = dark ? '#11192C' : '#FFFFFF';
  for (const [state, palette] of Object.entries(colors)) {
    const id = 'camera-' + state;
    if (map.hasImage(id)) continue;
    const ink = palette[dark ? 1 : 0];
    ctx.clearRect(0,0,24,24);
    ctx.beginPath();
    ctx.arc(12,12,11,0,Math.PI*2);
    ctx.fillStyle = surface;
    ctx.fill();
    ctx.strokeStyle = ink;
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.fillStyle = ink;
    ctx.beginPath();
    ctx.roundRect(5,7.5,10,9,2);
    ctx.moveTo(16,10);
    ctx.lineTo(19.5,8);
    ctx.lineTo(19.5,16);
    ctx.lineTo(16,14);
    ctx.fill();
    if (state === 'starting') {
      ctx.beginPath();
      ctx.arc(18,5,2.5,0,Math.PI*2);
      ctx.fill();
    } else if (state === 'degraded') {
      ctx.beginPath();
      ctx.moveTo(7,19);
      ctx.lineTo(16,5);
      ctx.strokeStyle = surface;
      ctx.lineWidth = 4;
      ctx.stroke();
      ctx.strokeStyle = ink;
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    map.addImage(id, ctx.getImageData(0,0,48,48), { pixelRatio: 2 });
  }
}

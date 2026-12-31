// Public viewer links only. The provider denies cross-origin framing; no stream
// proxy, polling, or geographic camera positions are inferred.
export const stationCameraViewers = [
  { id: 'Manggarai-302', name: 'Manggarai 302', station: 'Stasiun Manggarai', operator: 'DJKA Kemenhub', url: 'https://cctv-stasiun.kemenhub.go.id/stream.html?src=Manggarai-302' },
  { id: 'Manggarai-802', name: 'Manggarai 802', station: 'Stasiun Manggarai', operator: 'DJKA Kemenhub', url: 'https://cctv-stasiun.kemenhub.go.id/stream.html?src=Manggarai-802' },
] as const;

export function filterStationCameraViewers(query: string) {
  const q = query.trim().toLowerCase();
  return stationCameraViewers.filter(camera =>
    [camera.id, camera.name, camera.station, camera.operator].some(field => field.toLowerCase().includes(q))
  );
}

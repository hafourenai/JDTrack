import type { CctvCamera } from '@/types/transit';
import { adaptRest } from './staticAdapter';

export function cameraUrl(path: string, includeAll = false) {
  const [base, query] = path.split('?');
  const params = new URLSearchParams(query);
  if (includeAll) params.set('all', 'true');
  else params.delete('all');
  return base + (params.toString() ? '?' + params.toString() : '');
}

export function catalogReader(request = fetch) {
  let active: AbortController | undefined;
  async function read(path: string, includeAll: boolean) {
    active?.abort();
    active = new AbortController();
    const { signal } = active;
    try {
      const response = await request(cameraUrl(path, includeAll), { cache: 'no-store', signal });
      if (!response.ok) throw new Error('Catalog unavailable');
      const data = await response.json();
      if (signal.aborted) return;
      if (!Array.isArray(data?.cameras)) throw new Error('Invalid catalog');
      // The API already applied server-side curation, including featured ID overrides.
      return adaptRest(data, true).cameras;
    } catch (error) {
      if (!signal.aborted) throw error;
    }
  }
  read.cancel = () => active?.abort();
  return read;
}

export function selectedCamera(rows: CctvCamera[], id: string | null) {
  return id ? rows.find(row => row.camera_id === id) ?? null : null;
}

export function cameraSummary(rows: CctvCamera[], includeAll: boolean) {
  return rows.length + ' kamera' + (includeAll
    ? ' · ' + rows.filter(row => row.featured === false).length + ' non-unggulan'
    : ' unggulan');
}

export function cameraLabel(camera: CctvCamera) {
  if (camera.stream_state === 'starting') return 'Menyalakan';
  return { online: 'Online', standby: 'Standby', degraded: 'Degraded', offline: 'Offline' }[camera.status];
}

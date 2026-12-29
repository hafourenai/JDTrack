import { details, feedError, forecastText, newest, type Snapshot } from './hazards';
import { fleet, type Counts, type RequestCommand } from './voice';
import type { Forecast, Warning } from '../hooks/useBmkg';

type Read = (path: string) => Promise<Partial<Snapshot> & {status:string; items?: (Forecast | Warning)[]}>;

export async function report(command: RequestCommand, read: Read, counts?: Counts): Promise<string> {
  async function weather(area = '') {
    const data = await read('bmkg/weather');
    const rows = (data.items ?? []).filter((r): r is Forecast => 'code' in r || 'village' in r);
    const row = rows.find(p => [p.city,p.village].some(name => name?.toLowerCase().includes(area)));
    const error = feedError(data.status);
    if (!error && row) return forecastText(row);
    return 'Cuaca ' + area + ' · ' + (error || (rows.length ? 'wilayah tidak ditemukan' : 'prakiraan tidak tersedia')) + '. Sumber: BMKG';
  }
  async function warnings() {
    const data = await read('bmkg/warnings');
    const rows = (data.items ?? []).filter((r): r is Warning => 'headline' in r);
    const headlines = rows.slice(0,3).map(r => r.headline + ', ' + r.areas.slice(0,3).join(', '));
    return (feedError(data.status) ? 'Peringatan · ' + feedError(data.status) :
      rows.length ? rows.length + ' peringatan aktif. ' + headlines.join('. ') : 'Tidak ada peringatan aktif') + '. Sumber: BMKG';
  }
  async function quake() {
    const messages = [];
    for (const source of ['BMKG','USGS']) {
      const local = source === 'BMKG';
      const data = await read(local ? 'bmkg/earthquakes' : 'earthquakes');
      const event = newest(data.features ?? []);
      if (data.status === 'ok' && event) {
        messages.push('Gempa terbaru. ' + details(local ? 'bmkg' : 'earthquakes',source,event.properties ?? {}));
        break;
      }
      messages.push('Gempa · ' + (feedError(data.status) || 'tidak ada data') + '. Sumber: ' + source);
    }
    return messages.join('. ');
  }
  if (command.type === 'forecast') return weather(command.value);
  switch (command.value) {
    case 'help': return 'Cuaca Depok, angin Jakarta Pusat, peringatan dini, gempa terbaru, status lalu lintas, ke Depok, mode suhu, mode cuaca, mode gempa, mode normal.';
    case 'fleet': return fleet(counts);
    case 'warnings': return warnings();
    case 'quake': return quake();
    case 'all': return [...await Promise.all([weather(), warnings(), quake()]), fleet(counts)].join('. ');
  }
}

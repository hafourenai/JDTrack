import type { Hazard, Mode } from './hazards';
import type { ThemePreference } from '@/types/transit';

// scripts/build_static_transit.py (KRL stops and Monas), plus TransitMap's initial center.
export const places = {
  bogor: [106.7906, -6.5946],
  depok: [106.8172, -6.4049],
  'depok baru': [106.8217, -6.3911],
  manggarai: [106.8502, -6.2099],
  monas: [106.8231, -6.1753],
  jakarta: [106.8272, -6.1920],
  jabodetabek: [106.8272, -6.1920],
} as const;

export type RequestCommand =
  | { type: 'forecast'; value: string }
  | { type: 'report'; value: 'warnings' | 'quake' | 'fleet' | 'help' | 'all' };
export type Command =
  | RequestCommand
  | { type: Hazard | 'weather' | 'warnings' | 'traffic'; value: boolean }
  | { type: 'view'; value: keyof typeof places }
  | { type: 'theme'; value: ThemePreference }
  | { type: 'mode'; value: Mode };

export function parseVoice(text: string): Command | null {
  const phrase = text.toLowerCase().replace(/[.,!?]/g, '').trim().replace(/\s+/g, ' ');
  if (/^(mode cuaca|mode angin|angin)$/.test(phrase)) return {type:'mode',value:'NVG'};
  if (phrase === 'mode suhu') return {type:'mode',value:'FLIR'};
  if (phrase === 'mode gempa') return {type:'mode',value:'CRT'};
  if (/^(peringatan dini|cuaca ekstrem|warnings)$/.test(phrase)) return {type:'report',value:'warnings'};
  if (/^(gempa terbaru|cek gempa|latest earthquake)$/.test(phrase)) return {type:'report',value:'quake'};
  if (/^(ringkasan armada|status lalu lintas|fleet status)$/.test(phrase)) return {type:'report',value:'fleet'};
  if (/^(bantuan|help)$/.test(phrase)) return {type:'report',value:'help'};
  if (/^(ringkasan suara|briefing)$/.test(phrase)) return {type:'report',value:'all'};
  const place = phrase.replace(/^(?:ke|pergi ke|terbang ke|fly to|go to|zoom to|reset) /, '')
    .replace(/^stasiun /, '').replace(/ station$/, '');
  if (Object.prototype.hasOwnProperty.call(places, place)) {
    return { type: 'view', value: place as keyof typeof places };
  }
  if (/^(reset|reset view|reset peta)$/.test(phrase)) return { type: 'view', value: 'jabodetabek' };
  if (/^(matikan filter|filter off|turn off filter)$/.test(phrase)) return { type: 'mode', value: 'Normal' };
  const mode = phrase.replace(/^(mode|filter|aktifkan) | mode$/g, '').replace(/ /g, '');
  for (const value of ['Normal', 'FLIR', 'NVG', 'CRT'] as const) {
    if (mode === value.toLowerCase()) return { type: 'mode', value };
  }
  const theme = phrase.replace(/^(tema|theme) | theme$/g, '');
  if (/^(terang|light)$/.test(theme)) return { type: 'theme', value: 'light' };
  if (/^(gelap|dark)$/.test(theme)) return { type: 'theme', value: 'dark' };
  if (/^(otomatis|auto)$/.test(theme)) return { type: 'theme', value: 'auto' };

  const layers = {
    earthquakes: ['gempa', 'gempa bumi', 'earthquake', 'earthquakes'],
    wildfires: ['karhutla', 'hotspot', 'hotspots', 'wildfire', 'wildfires', 'kebakaran hutan'],
    bmkg: ['gempa bmkg', 'bmkg earthquakes'],
    weather: ['cuaca', 'weather'],
    warnings: ['peringatan', 'peringatan dini', 'warnings'],
    traffic: ['traffic', 'lalu lintas'],
  };
  for (const type of ['earthquakes', 'wildfires', 'traffic', 'bmkg', 'weather', 'warnings'] as const) {
    for (const name of layers[type]) {
      if (['aktifkan ', 'nyalakan ', 'tampilkan ', 'turn on ', 'show '].some(p => phrase === p + name)
          || [' on', ' nyala', ' aktif'].some(s => phrase === name + s)) return { type, value: true };
      if (['matikan ', 'nonaktifkan ', 'sembunyikan ', 'turn off ', 'hide '].some(p => phrase === p + name)
          || [' off', ' mati', ' nonaktif'].some(s => phrase === name + s)) return { type, value: false };
    }
  }
  const area = phrase.match(/^(?:cuaca|suhu|angin|kelembapan|hujan|weather|wind|temperature)(?: di)? (.+)$/);
  if (area) return {type:'forecast',value:area[1]};
  return null;
}

export type Counts = Partial<Record<import('@/types/transit').VehicleSource, number>>;
export function fleet(counts?: Counts) {
  if (!counts || !Object.keys(counts).length) return 'Data armada tidak tersedia.';
  return 'Armada terakhir. GPS langsung ' + (counts.live_gps ?? 0) +
    ', komunitas ' + (counts.crowd ?? 0) + ', simulasi jadwal dengan lalu lintas ' +
    (counts.schedule_traffic_sim ?? 0) + ', simulasi jadwal ' + (counts.schedule_sim ?? 0) + '.';
}

export function speak(text: string, synth?: SpeechSynthesis, Utterance?: typeof SpeechSynthesisUtterance,
  done?: () => void) {
  if (!synth || !Utterance) return done?.();
  try {
    synth.cancel();
    const u = new Utterance(text);
    u.lang = 'id-ID';
    const voices = synth.getVoices();
    const voice = voices.find(v => /^id-ID$/i.test(v.lang)) ?? voices.find(v => /^id\b/i.test(v.lang));
    if (voice) u.voice = voice;
    if (done) {
      u.onend = done;
      u.onerror = done;
    }
    synth.speak(u);
  } catch { done?.(); }
}

const configuredApiBase =
  process.env.NEXT_PUBLIC_API_URL ?? process.env.NEXT_PUBLIC_API_BASE ?? '';

export const API_BASE = configuredApiBase.replace(/\/+$/, '') || 'http://127.0.0.1:8000';

const configuredWsUrl = process.env.NEXT_PUBLIC_WS_URL?.trim();
const apiDerivedWsUrl = API_BASE.replace(/^http:/i, 'ws:').replace(/^https:/i, 'wss:');

export const WS_URL = configuredWsUrl
  ? /\/api\/live\/?$/i.test(configuredWsUrl)
    ? configuredWsUrl.replace(/\/+$/, '')
    : `${configuredWsUrl.replace(/\/+$/, '')}/api/live`
  : `${apiDerivedWsUrl}/api/live`;

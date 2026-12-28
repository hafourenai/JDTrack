'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { createAnimatedEntry, type AnimatedVehicle } from '@/lib/polylineAnim';
import {
  adaptCore,
  adaptPatterns,
  adaptRest,
  type RawCorePayload,
  type RawPatternsPayload,
  type RawRestPayload,
} from '@/lib/staticAdapter';
import type {
  CctvCamera,
  MetaResponse,
  PatternItem,
  PatternPoint,
  RouteItem,
  StopItem,
  TrafficCorridor,
  VehicleState,
  WsInboundMessage,
} from '@/types/transit';

import { API_BASE, WS_URL } from '@/lib/env';
const STATIC_VERSION_RE = /^[a-f0-9]{16}$/;
export const MAX_BBOX_SPAN = 0.44;
const VIEW_DEBOUNCE_MS = 250;
const CCTV_REFRESH_MS = 60_000;

function resolveApiUrl(url?: string | null): string | undefined {
  if (!url) return undefined;
  return url.startsWith('/') ? `${API_BASE}${url}` : url;
}

export function clampViewportBbox(
  rawBbox: [number, number, number, number],
  maxSpan = MAX_BBOX_SPAN
): { bbox: [number, number, number, number]; clamped: boolean } {
  let [w, s, e, n] = rawBbox;
  let clamped = false;

  const lonSpan = e - w;
  if (lonSpan > maxSpan) {
    const centerLon = (w + e) / 2;
    w = Math.max(-180, centerLon - maxSpan / 2);
    e = Math.min(180, centerLon + maxSpan / 2);
    if (e - w > maxSpan) e = w + maxSpan;
    clamped = true;
  }

  const latSpan = n - s;
  if (latSpan > maxSpan) {
    const centerLat = (s + n) / 2;
    s = Math.max(-90, centerLat - maxSpan / 2);
    n = Math.min(90, centerLat + maxSpan / 2);
    if (n - s > maxSpan) n = s + maxSpan;
    clamped = true;
  }

  // Round to 3 decimals and guarantee span never exceeds maxSpan (so backend 0.05° outward quantize stays <= 0.50°)
  let rw = Number(w.toFixed(3));
  let rs = Number(s.toFixed(3));
  let re = Number(e.toFixed(3));
  let rn = Number(n.toFixed(3));

  if (re - rw > maxSpan) {
    rw = Number((Math.ceil(w * 1000) / 1000).toFixed(3));
    re = Number((Math.floor(e * 1000) / 1000).toFixed(3));
    if (re - rw > maxSpan) re = Number((rw + maxSpan).toFixed(3));
  }
  if (rn - rs > maxSpan) {
    rs = Number((Math.ceil(s * 1000) / 1000).toFixed(3));
    rn = Number((Math.floor(n * 1000) / 1000).toFixed(3));
    if (rn - rs > maxSpan) rn = Number((rs + maxSpan).toFixed(3));
  }

  if (re <= rw) re = Number(Math.min(180, rw + 0.001).toFixed(3));
  if (rn <= rs) rn = Number(Math.min(90, rs + 0.001).toFixed(3));

  return { bbox: [rw, rs, re, rn], clamped };
}

export function useTransitFeed(showAllCameras = false) {
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [isTruncated, setIsTruncated] = useState(false);
  const [isViewportClamped, setIsViewportClamped] = useState(false);
  const [routes, setRoutes] = useState<RouteItem[]>([]);
  const [stops, setStops] = useState<StopItem[]>([]);
  const [cameras, setCameras] = useState<CctvCamera[]>([]);
  const [trafficCorridors, setTrafficCorridors] = useState<TrafficCorridor[]>([]);
  const [patterns, setPatterns] = useState<PatternItem[]>([]);
  const [vehiclesSnapshot, setVehiclesSnapshot] = useState<VehicleState[]>([]);

  const patternMapRef = useRef<Map<string, PatternPoint[]>>(new Map());
  const animatedMapRef = useRef<Map<string, AnimatedVehicle>>(new Map());
  const wsRef = useRef<WebSocket | null>(null);
  const lastViewRef = useRef<{ bbox: [number, number, number, number]; zoom: number } | null>(null);
  const lastSentViewKeyRef = useRef<string | null>(null);
  const debounceTimerRef = useRef<number | null>(null);
  const loadedVersionRef = useRef<string | null>(null);
  const cctvApiLoadedRef = useRef<boolean>(false);

  // 1. Poll GET /api/meta
  useEffect(() => {
    if (!API_BASE) return;
    const controller = new AbortController();
    let timer: number;
    const fetchMeta = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/meta`, { cache: 'no-store', signal: controller.signal });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data: MetaResponse = await res.json();
        if (!controller.signal.aborted) setMeta(data);
      } catch {
        if (!controller.signal.aborted) {
          setMeta((prev) =>
            prev
              ? { ...prev, connected: false, stream_active: false }
              : {
                  connected: false,
                  stream_active: false,
                  active_vehicles: 0,
                  counts_by_source: {},
                  static_version: 'offline',
                  server_time: new Date().toISOString(),
                }
          );
        }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(fetchMeta, 15_000);
      }
    };

    // Let StrictMode's initial cleanup cancel the first mount before it sends a request.
    timer = window.setTimeout(fetchMeta, 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  // 2. Load versioned static snapshots matching backend STATIC_NAME regex: (core|rest|patterns)-{16-hex}.json
  useEffect(() => {
    if (!API_BASE) return;
    const ver = meta?.static_version;
    if (!ver || !STATIC_VERSION_RE.test(ver) || loadedVersionRef.current === ver) return;

    let cancelled = false;
    let retryTimer: number | undefined;
    const fetchJson = async <T,>(filename: string): Promise<T> => {
      const res = await fetch(`${API_BASE}/api/static/${filename}`);
      if (!res.ok) throw new Error(`HTTP ${res.status} for ${filename}`);
      return res.json() as Promise<T>;
    };

    const loadStatic = async () => {
      // Skip rest-{ver}.json on browser load: it contains backend-only trips/stop_times (tens of MB),
      // while CCTV cameras and traffic corridors are served by /api/cctv/cameras and /api/traffic/corridors.
      const [patRes, coreRes] = await Promise.allSettled([
        fetchJson<RawPatternsPayload>(`patterns-${ver}.json`),
        fetchJson<RawCorePayload>(`core-${ver}.json`),
      ]);
      if (cancelled) return;
      if (patRes.status === 'fulfilled' && coreRes.status === 'fulfilled') {
        loadedVersionRef.current = ver;
      } else {
        retryTimer = window.setTimeout(loadStatic, 15_000);
      }

      const adaptedPatterns = patRes.status === 'fulfilled' ? adaptPatterns(patRes.value) : [];
      if (patRes.status === 'fulfilled') {
        const nextPatMap = new Map<string, PatternPoint[]>();
        for (const p of adaptedPatterns) nextPatMap.set(p.pattern_id, p.points);
        patternMapRef.current = nextPatMap;
        setPatterns(adaptedPatterns);

        // Re-project vehicles that arrived via WS before patterns finished loading
        const now = performance.now();
        for (const [vid, entry] of animatedMapRef.current.entries()) {
          if (entry.baseDistM === null && nextPatMap.has(entry.state.pattern_id)) {
            animatedMapRef.current.set(vid, createAnimatedEntry(entry.state, nextPatMap, now, entry));
          }
        }
      }

      if (coreRes.status === 'fulfilled') {
        const { routes: nextRoutes, stops: nextStops } = adaptCore(coreRes.value, adaptedPatterns);
        setRoutes(nextRoutes);
        setStops(nextStops);
      }
    };

    loadStatic();
    return () => {
      cancelled = true;
      window.clearTimeout(retryTimer);
    };
  }, [meta?.static_version]);

  // 2b. Fetch live CCTV catalog & health status from /api/cctv/cameras every 60s
  useEffect(() => {
    if (!API_BASE) return;
    let active = true;
    const fetchCctv = async () => {
      try {
        const url = showAllCameras
          ? `${API_BASE}/api/cctv/cameras?all=true`
          : `${API_BASE}/api/cctv/cameras`;
        const res = await fetch(url, { cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data: RawRestPayload = await res.json();
        if (!active) return;
        const { cameras: adapted } = adaptRest(data);
        const normalized: CctvCamera[] = adapted.map((cam) => ({
          ...cam,
          stream_url: resolveApiUrl(cam.stream_url) ?? cam.stream_url,
          snapshot_url: resolveApiUrl(cam.snapshot_url),
        }));
        cctvApiLoadedRef.current = true;
        setCameras(normalized);
      } catch {
        // Keep existing camera list if backend CCTV endpoint is temporarily unavailable
      }
    };

    fetchCctv();
    const id = window.setInterval(fetchCctv, CCTV_REFRESH_MS);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, [showAllCameras]);

  // 3. WebSocket /api/live with exponential backoff
  useEffect(() => {
    if (!API_BASE) return;
    let closedByCleanup = false;
    let attempt = 0;
    let retryTimer: number | null = null;
    let staleTimer: number | undefined;

    const connect = () => {
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        attempt = 0;
        lastSentViewKeyRef.current = null;
        if (lastViewRef.current) {
          const payload = { type: 'view' as const, ...lastViewRef.current };
          lastSentViewKeyRef.current = JSON.stringify(payload);
          ws.send(JSON.stringify(payload));
        }
      };

      ws.onmessage = (event) => {
        if (closedByCleanup) return;
        try {
          const msg: WsInboundMessage = JSON.parse(event.data);
          const now = performance.now();
          if (msg.type === 'feed' || msg.type === 'snap' || msg.type === 'delta' || msg.type === 'tick') {
            setWsConnected(true);
            window.clearTimeout(staleTimer);
            staleTimer = window.setTimeout(() => setWsConnected(false), 20_000);
          }

          if (msg.type === 'hello') {
            if (STATIC_VERSION_RE.test(msg.static_version)) {
              setMeta((prev) => {
                if (prev && STATIC_VERSION_RE.test(prev.static_version)) return prev;
                return {
                  connected: prev?.connected ?? false,
                  stream_active: prev?.stream_active ?? false,
                  active_vehicles: prev?.active_vehicles ?? 0,
                  counts_by_source: prev?.counts_by_source ?? {},
                  counts_by_route: prev?.counts_by_route,
                  static_version: msg.static_version,
                  server_time: prev?.server_time ?? new Date().toISOString(),
                };
              });
            }
          } else if (msg.type === 'feed') {
            setMeta((prev) => ({
              connected: msg.connected,
              stream_active: msg.stream_active,
              active_vehicles: msg.active_vehicles,
              counts_by_source: msg.counts_by_source ?? prev?.counts_by_source ?? {},
              counts_by_route: msg.counts_by_route,
              static_version: prev?.static_version ?? 'unbuilt',
              server_time: prev?.server_time ?? new Date().toISOString(),
            }));
          } else if (msg.type === 'snap') {
            const prevMap = animatedMapRef.current;
            const nextMap = new Map<string, AnimatedVehicle>();
            for (const v of msg.vehicles) {
              nextMap.set(
                v.vehicle_id,
                createAnimatedEntry(v, patternMapRef.current, now, prevMap.get(v.vehicle_id))
              );
            }
            animatedMapRef.current = nextMap;
            setVehiclesSnapshot(msg.vehicles);
            setIsTruncated(Boolean(msg.truncated));
          } else if (msg.type === 'delta') {
            const map = animatedMapRef.current;
            for (const id of msg.removed) map.delete(id);
            for (const v of msg.vehicles) {
              map.set(
                v.vehicle_id,
                createAnimatedEntry(v, patternMapRef.current, now, map.get(v.vehicle_id))
              );
            }
            setVehiclesSnapshot(Array.from(map.values(), (entry) => entry.state));
            setIsTruncated(Boolean(msg.truncated));
          }
        } catch {
          // Ignore malformed JSON frames
        }
      };

      ws.onerror = () => setWsConnected(false);
      ws.onclose = () => {
        window.clearTimeout(staleTimer);
        setWsConnected(false);
        if (!closedByCleanup) {
          const delay = Math.min(10_000, 1000 * 2 ** attempt);
          attempt += 1;
          retryTimer = window.setTimeout(connect, delay);
        }
      };
    };

    connect();
    return () => {
      closedByCleanup = true;
      window.clearTimeout(staleTimer);
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (debounceTimerRef.current !== null) window.clearTimeout(debounceTimerRef.current);
      wsRef.current?.close();
    };
  }, []);

  // 2c. Fetch live arterial traffic corridors every 60s
  useEffect(() => {
    if (!API_BASE) return;
    let active = true;
    const fetchTraffic = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/traffic/corridors`, { cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data: { corridors?: TrafficCorridor[] } = await res.json();
        if (active && Array.isArray(data.corridors)) {
          setTrafficCorridors(data.corridors);
        }
      } catch {
        // Keep last known corridors if API is temporarily unreachable.
      }
    };
    fetchTraffic();
    const id = window.setInterval(fetchTraffic, 60_000);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, []);

  // 4. Send viewport bbox clamped to <= 0.44° and debounced 250ms
  const sendViewport = useCallback((rawBbox: [number, number, number, number], zoom: number) => {
    const { bbox, clamped } = clampViewportBbox(rawBbox, MAX_BBOX_SPAN);
    const roundedZoom = Number(zoom.toFixed(1));
    setIsViewportClamped(clamped);
    lastViewRef.current = { bbox, zoom: roundedZoom };

    if (debounceTimerRef.current !== null) window.clearTimeout(debounceTimerRef.current);
    debounceTimerRef.current = window.setTimeout(() => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;
      const payload = { type: 'view' as const, bbox, zoom: roundedZoom };
      const serialized = JSON.stringify(payload);
      if (serialized === lastSentViewKeyRef.current) return;
      lastSentViewKeyRef.current = serialized;
      wsRef.current.send(serialized);
    }, VIEW_DEBOUNCE_MS);
  }, []);

  const isStreamActive = Boolean(wsConnected && meta?.stream_active && meta.active_vehicles > 0);

  return {
    meta,
    isStreamActive,
    isTruncated,
    isViewportClamped,
    routes,
    stops,
    cameras,
    trafficCorridors,
    patterns,
    vehiclesSnapshot,
    animatedMapRef,
    patternMapRef,
    sendViewport,
  };
}

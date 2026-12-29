'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Map as MapLibreMap } from 'maplibre-gl';
import {
  Activity,
  AlertTriangle,
  Bus,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock,
  Crosshair,
  Layers,
  Map as MapIcon,
  Minus,
  Moon,
  Navigation,
  Plus,
  Radio,
  Route as RouteIcon,
  Search,
  Compass,
  Sun,
  SunMoon,
  Video,
  WifiOff,
  X,
  ZoomIn,
} from 'lucide-react';
import { useTimeTheme } from '@/hooks/useTimeTheme';
import { useTransitFeed } from '@/hooks/useTransitFeed';
import { haversineDistanceM } from '@/lib/polylineAnim';
import { MapTools } from './MapTools';
import { TransitMap } from './TransitMap';
import { cameraLabel, cameraSummary, selectedCamera as findCamera } from '@/lib/cameras';
import { CctvPlayerCard } from './CctvPlayerCard';
import { API_BASE } from '@/lib/env';
import type { CctvCamera, NavTab, VehicleSource, VehicleState } from '@/types/transit';

const SOURCE_META: Record<
  VehicleSource,
  { label: string; desc: string; isLive: boolean; tone: string }
> = {
  live_gps: {
    label: 'Telemetri Live GPS',
    desc: 'Posisi diterima langsung dari unit GPS armada.',
    isLive: true,
    tone: 'bg-primary-container/75 border border-primary/50 text-on-primary-container',
  },
  crowd: {
    label: 'Laporan Komunitas Aktif',
    desc: 'Posisi terverifikasi dari telemetri penumpang aktif.',
    isLive: true,
    tone: 'bg-secondary-container/75 border border-crowd/50 text-on-secondary-container',
  },
  schedule_traffic_sim: {
    label: 'Estimasi Lalu Lintas',
    desc: 'Posisi dihitung dari jadwal & kondisi lalu lintas terkini.',
    isLive: false,
    tone: 'bg-warning-container/75 border border-dashed border-warning text-on-warning-container',
  },
  schedule_sim: {
    label: 'Prediksi Jadwal',
    desc: 'Posisi dihitung dari jadwal & kurva gerak tanpa sensor lalu lintas.',
    isLive: false,
    tone: 'bg-surface-container border border-dashed border-outline-variant text-on-surface',
  },
};

function formatClockFromSec(sec: number): string {
  const total = ((Math.round(sec) % 86400) + 86400) % 86400;
  const hh = Math.floor(total / 3600);
  const mm = Math.floor((total % 3600) / 60);
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
}

function formatTrainTitle(v: VehicleState, fallbackTitle: string): string {
  if (!v.train_number) return fallbackTitle;
  const no = v.train_number.trim();
  const isRail = v.mode_category === 'rail';
  if (!isRail) return `${fallbackTitle} · ${no}`;
  return /^[0-9]+$/.test(no) ? `KA ${no}` : no;
}

function withStopNoun(name: string, isRail: boolean): string {
  const trimmed = name.trim();
  const lower = trimmed.toLowerCase();
  if (lower.startsWith('stasiun ') || lower.startsWith('halte ') || lower.startsWith('terminal ')) {
    return trimmed;
  }
  return `${isRail ? 'Stasiun' : 'Halte'} ${trimmed}`;
}

const NAV_ITEMS = [
  { id: 'peta', label: 'Peta', icon: MapIcon },
  { id: 'rute', label: 'Rute', icon: RouteIcon },
  { id: 'halte', label: 'Halte', icon: Bus },
  { id: 'cctv', label: 'CCTV', icon: Video },
] as const;

const MODE_FILTERS = ['Semua', 'TransJakarta', 'KRL', 'MRT', 'LRT', 'Feeder'] as const;

const SHEET_TITLES: Record<Exclude<NavTab, 'peta'>, string> = {
  rute: 'Rute & Koridor',
  halte: 'Halte & Stasiun',
  cctv: 'Kamera CCTV',
};

const hexColor = (c: string) => (c.startsWith('#') ? c : `#${c}`);

function formatDelay(delaySec: number): { text: string; className: string } {
  if (delaySec < -60) {
    return { text: `${Math.round(delaySec / 60)} mnt`, className: 'text-crowd' };
  }
  if (delaySec <= 120) return { text: 'Tepat Waktu', className: 'text-primary' };
  const mins = Math.round(delaySec / 60);
  if (delaySec <= 300) return { text: `+${mins} mnt`, className: 'text-warning' };
  return { text: `+${mins} mnt`, className: 'text-error' };
}

export function TransitShell() {
  const mapRef = useRef<MapLibreMap | null>(null);
  const [mapPitch, setMapPitch] = useState(0);
  const sheetDragStartYRef = useRef<number | null>(null);

  const [showAllCameras, setShowAllCameras] = useState(false);

  const {
    meta,
    isStreamActive,
    isTruncated,
    isViewportClamped,
    routes,
    stops,
    cameras,
    cameraStatus,
    trafficCorridors,
    patterns,
    vehicleRevision,
    animatedMapRef,
    patternMapRef,
    sendViewport,
  } = useTransitFeed(showAllCameras);

  const { themeReady, preference, resolvedTheme, clockLabel, cyclePreference, chooseTheme } = useTimeTheme(
    meta?.server_time
  );

  const [activeTab, setActiveTab] = useState<NavTab>('rute');
  const [sheetExpanded, setSheetExpanded] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [modeFilter, setModeFilter] = useState<string>('Semua');
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [selectedVehicleFallback, setSelectedVehicleFallback] = useState<VehicleState | null>(null);
  const [cameraId, setCameraId] = useState<string | null>(null);
  const [showCctv, setShowCctv] = useState(true);
  const [showTraffic, setShowTraffic] = useState(true);
  const [showEstimated, setShowEstimated] = useState(true);
  const [followVehicleId, setFollowVehicleId] = useState<string | null>(null);

  // Tahap 4: Crowdsourced live tracking state
  const [sharingVehicleId, setSharingVehicleId] = useState<string | null>(null);
  const [sharingRiders, setSharingRiders] = useState<number>(0);
  const [sharingError, setSharingError] = useState<string | null>(null);
  const watchIdRef = useRef<number | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const lastPingAtRef = useRef<number>(0);
  const sharingVehicleRef = useRef<string | null>(null);
  sharingVehicleRef.current = sharingVehicleId;

  const stopCrowdSharing = useCallback(async (vehicleId?: string | null) => {
    if (watchIdRef.current !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchIdRef.current);
      watchIdRef.current = null;
    }
    const targetId = vehicleId ?? sharingVehicleRef.current;
    const sid = sessionIdRef.current;
    setSharingVehicleId(null);
    setSharingRiders(0);
    if (targetId && sid) {
      try {
        await fetch(
          `${API_BASE}/api/crowd/ping/${encodeURIComponent(targetId)}?session_id=${encodeURIComponent(sid)}`,
          { method: 'DELETE', keepalive: true }
        );
      } catch {
        // Best-effort cleanup
      }
    }
  }, []);

  const startCrowdSharing = useCallback(
    (vehicleId: string) => {
      if (typeof navigator === 'undefined' || !navigator.geolocation) {
        setSharingError('Perangkat ini tidak mendukung GPS browser.');
        return;
      }
      if (!sessionIdRef.current) {
        sessionIdRef.current =
          typeof crypto !== 'undefined' && crypto.randomUUID
            ? crypto.randomUUID()
            : `jd-${Math.random().toString(36).slice(2, 12)}`;
      }
      setSharingError(null);
      setSharingVehicleId(vehicleId);
      lastPingAtRef.current = 0;

      watchIdRef.current = navigator.geolocation.watchPosition(
        async (pos) => {
          const nowMs = Date.now();
          if (nowMs - lastPingAtRef.current < 4800) return;
          lastPingAtRef.current = nowMs;
          const sid = sessionIdRef.current;
          if (!sid) return;
          try {
            const res = await fetch(`${API_BASE}/api/crowd/ping`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                session_id: sid,
                vehicle_id: vehicleId,
                lat: pos.coords.latitude,
                lon: pos.coords.longitude,
                accuracy_m: pos.coords.accuracy ?? 25,
                speed_mps: pos.coords.speed ?? undefined,
                bearing: pos.coords.heading ?? undefined,
                timestamp: new Date(pos.timestamp).toISOString(),
              }),
            });
            if (res.status === 422) {
              const err = await res.json().catch(() => ({}));
              setSharingError(err.detail ?? 'Posisi terlalu jauh dari rute atau akurasi GPS rendah.');
              await stopCrowdSharing(vehicleId);
              return;
            }
            if (res.ok) {
              const body = await res.json();
              setSharingRiders(Number(body.riders ?? 1));
            }
          } catch {
            // Keep watchPosition alive on transient network hiccup
          }
        },
        (geoErr) => {
          setSharingError(geoErr.message || 'Gagal membaca lokasi GPS.');
          void stopCrowdSharing(vehicleId);
        },
        { enableHighAccuracy: true, maximumAge: 3000, timeout: 10000 }
      );
    },
    [stopCrowdSharing]
  );

  // Stop sharing automatically when inspector closes, switches vehicle, or tab closes
  useEffect(() => {
    const inspectedId = selectedVehicleFallback?.vehicle_id ?? null;
    if (sharingVehicleId && inspectedId !== sharingVehicleId) {
      void stopCrowdSharing(sharingVehicleId);
    }
    if (followVehicleId && inspectedId !== followVehicleId) {
      setFollowVehicleId(null);
    }
  }, [selectedVehicleFallback?.vehicle_id, sharingVehicleId, followVehicleId, stopCrowdSharing]);

  useEffect(() => {
    const onUnload = () => {
      if (sharingVehicleRef.current && sessionIdRef.current) {
        void stopCrowdSharing(sharingVehicleRef.current);
      }
    };
    window.addEventListener('beforeunload', onUnload);
    return () => {
      window.removeEventListener('beforeunload', onUnload);
      if (sharingVehicleRef.current) {
        void stopCrowdSharing(sharingVehicleRef.current);
      }
    };
  }, [stopCrowdSharing]);

  const counts = meta?.counts_by_source ?? {};
  const liveCount = (counts.live_gps ?? 0) + (counts.crowd ?? 0);
  const estCount = (counts.schedule_traffic_sim ?? 0) + (counts.schedule_sim ?? 0);
  const streamLabel = !isStreamActive
    ? 'Terputus'
    : meta?.connected && counts.live_gps
      ? 'Live GPS'
      : counts.crowd
        ? 'Komunitas'
        : counts.schedule_traffic_sim
          ? 'Simulasi + Lalu Lintas'
          : 'Aktif (Estimasi)';

  // Live-update the inspected vehicle whenever a WS delta arrives
  const selectedVehicle = useMemo(() => {
    if (!selectedVehicleFallback) return null;
    return (
      animatedMapRef.current.get(selectedVehicleFallback.vehicle_id)?.state ??
      selectedVehicleFallback
    );
  }, [selectedVehicleFallback, animatedMapRef, vehicleRevision]);

  // Live-update the selected CCTV camera when the 60s health refresh arrives
  const selectedCamera = useMemo(() => findCamera(cameras, cameraId), [cameras, cameraId]);
  useEffect(() => {
    if (cameraId && !selectedCamera) setCameraId(null);
  }, [cameraId, selectedCamera]);

  // Spatial fusion: closest CCTV camera within 1.5 km of the inspected vehicle
  const nearestCamera = useMemo(() => {
    if (!selectedVehicle || cameras.length === 0) return null;
    let bestActive: { camera: CctvCamera; distanceM: number } | null = null;
    let bestAny: { camera: CctvCamera; distanceM: number } | null = null;
    for (const cam of cameras) {
      const dist = haversineDistanceM(
        selectedVehicle.lon,
        selectedVehicle.lat,
        cam.lon,
        cam.lat
      );
      if (dist > 1500) continue;
      if (!bestAny || dist < bestAny.distanceM) {
        bestAny = { camera: cam, distanceM: dist };
      }
      if (cam.status !== 'offline' && (!bestActive || dist < bestActive.distanceM)) {
        bestActive = { camera: cam, distanceM: dist };
      }
    }
    const chosen = bestActive ?? bestAny;
    return chosen ? { camera: chosen.camera, distanceM: Math.round(chosen.distanceM) } : null;
  }, [selectedVehicle, cameras]);

  const handleBreakFollow = useCallback(() => {
    setFollowVehicleId(null);
  }, []);

  const routeCounts = meta?.counts_by_route;

  const q = searchQuery.trim().toLowerCase();

  const filteredRoutes = useMemo(
    () =>
      routes.filter((r) => {
        const matchMode = modeFilter === 'Semua' || r.mode === modeFilter;
        const matchText =
          !q ||
          r.short_name.toLowerCase().includes(q) ||
          r.long_name.toLowerCase().includes(q) ||
          r.mode.toLowerCase().includes(q);
        return matchMode && matchText;
      }),
    [routes, modeFilter, q]
  );

  const filteredStops = useMemo(
    () =>
      stops.filter(
        (s) =>
          !q ||
          s.name.toLowerCase().includes(q) ||
          s.routes.some((r) => r.toLowerCase().includes(q))
      ),
    [stops, q]
  );

  const filteredCameras = useMemo(
    () =>
      cameras.filter(
        (c) =>
          !q ||
          c.name.toLowerCase().includes(q) ||
          c.corridor.toLowerCase().includes(q) ||
          c.operator.toLowerCase().includes(q)
      ),
    [cameras, q]
  );

  const flyTo = useCallback((lon: number, lat: number, zoom = 15) => {
    mapRef.current?.easeTo({ center: [lon, lat], zoom, duration: 550 });
  }, []);

  const locateMe = () => {
    navigator.geolocation?.getCurrentPosition((pos) => {
      flyTo(pos.coords.longitude, pos.coords.latitude, 14.5);
    });
  };

  const handleMobileTabClick = (id: NavTab) => {
    if (id === activeTab && id !== 'peta') {
      setActiveTab('peta');
      setSheetExpanded(false);
    } else {
      setActiveTab(id);
      if (id === 'peta') setSheetExpanded(false);
    }
  };

  const handleSheetPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    sheetDragStartYRef.current = e.clientY;
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };

  const handleSheetPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (sheetDragStartYRef.current === null) return;
    const deltaY = e.clientY - sheetDragStartYRef.current;
    sheetDragStartYRef.current = null;
    if (deltaY > 60) {
      if (sheetExpanded) setSheetExpanded(false);
      else setActiveTab('peta');
    } else if (deltaY < -40) {
      setSheetExpanded(true);
    }
  };

  const drawerOpen = activeTab !== 'peta';
  const activeResultCount =
    activeTab === 'rute'
      ? filteredRoutes.length
      : activeTab === 'halte'
      ? filteredStops.length
      : activeTab === 'cctv'
      ? filteredCameras.length
      : 0;

  const activeRoute = selectedVehicle
    ? routes.find((r) => r.route_id === selectedVehicle.route_id)
    : null;
  const sourceMeta = selectedVehicle ? SOURCE_META[selectedVehicle.source] : null;
  const delayInfo = selectedVehicle ? formatDelay(selectedVehicle.delay_sec) : null;
  const accuracyPct = selectedVehicle
    ? Math.round(
        selectedVehicle.confidence <= 1
          ? selectedVehicle.confidence * 100
          : selectedVehicle.confidence
      )
    : 0;
  const isSelectedRail =
    (selectedVehicle?.mode_category ?? activeRoute?.mode_category) === 'rail';
  const stopMap = useMemo(() => new Map(stops.map((s) => [s.stop_id, s])), [stops]);
  const upcomingStops = useMemo(() => {
    if (!selectedVehicle) return [];
    const pat = patterns.find((p) => p.pattern_id === selectedVehicle.pattern_id);
    if (!pat?.stops?.length) return [];
    const currentDist = selectedVehicle.dist_m ?? -1;
    return pat.stops
      .filter((st) => st.stop_dist_m > currentDist + 5)
      .slice(0, 4)
      .map((st) => ({
        stop_id: st.stop_id,
        name: stopMap.get(st.stop_id)?.name ?? st.stop_id,
        remainKm: Math.max(0, (st.stop_dist_m - Math.max(0, currentDist)) / 1000),
      }));
  }, [selectedVehicle, patterns, stopMap]);

  const [desktop, setDesktop] = useState(false);
  const [rowLimit, setRowLimit] = useState(50);
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 1024px)');
    const sync = () => setDesktop(wide.matches);
    sync();
    wide.addEventListener('change', sync);
    return () => wide.removeEventListener('change', sync);
  }, []);
  useEffect(() => setRowLimit(50), [activeTab, q, modeFilter, showAllCameras]);

  const drawerContent = useMemo(() => {
    if (!drawerOpen) return null;
    const more = activeResultCount > rowLimit && (
      <button type="button" className="shrink-0 py-2 text-sm text-primary font-semibold"
        onClick={() => setRowLimit((limit) => limit + 50)}>
        Tampilkan lebih banyak ({activeResultCount - rowLimit})
      </button>
    );
    return (
      <>
        <label className="relative flex items-center w-full shrink-0">
          <Search className="w-4 h-4 text-on-surface-variant absolute left-3 pointer-events-none" />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Cari koridor, rute, halte, atau CCTV..."
            className="w-full rounded-xl bg-surface-container border border-outline pl-9 pr-3 py-2 text-xs text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
          />
        </label>

        {activeTab === 'rute' && (
          <>
            <div className="flex flex-wrap gap-1.5 shrink-0">
              {MODE_FILTERS.map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setModeFilter(mode)}
                  className={`px-3 py-1 rounded-full text-xs font-medium transition-colors ${
                    modeFilter === mode
                      ? 'bg-primary text-on-primary'
                      : 'bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  {mode}
                </button>
              ))}
            </div>

            <div className="flex flex-col gap-2 overflow-y-auto custom-scroll pr-1 min-h-0">
              {filteredRoutes.length === 0 ? (
                <div className="rounded-xl bg-surface-container/50 border border-dashed border-outline-variant p-4 text-center text-xs text-on-surface-variant">
                  {routes.length === 0
                    ? 'Memuat daftar rute dari snapshot statis...'
                    : 'Tidak ada rute yang cocok dengan filter saat ini.'}
                </div>
              ) : (
                filteredRoutes.slice(0, rowLimit).map((r) => {
                  const c = routeCounts?.[r.route_id];
                  const selected = selectedRouteId === r.route_id;
                  return (
                    <button
                      key={r.route_id}
                      type="button"
                      onClick={() => setSelectedRouteId(selected ? null : r.route_id)}
                      className={`w-full text-left rounded-xl border px-3 py-2.5 flex items-center gap-3 transition-colors ${
                        selected
                          ? 'bg-surface-container border-primary/60'
                          : 'bg-surface-container/50 border-outline hover:bg-surface-container'
                      }`}
                    >
                      <span
                        style={{ backgroundColor: hexColor(r.color) }}
                        className="inline-flex items-center justify-center min-w-8 h-7 px-2 rounded-md text-white font-mono text-xs font-semibold shrink-0"
                      >
                        {r.short_name}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="font-headline text-sm font-semibold truncate">
                          {r.long_name}
                        </div>
                        <div className="font-mono text-xs text-on-surface-variant tabular-nums">
                          {r.mode} · {routeCounts ? c?.live ?? 0 : '–'} Live · {routeCounts ? c?.est ?? 0 : '–'} Est
                        </div>
                      </div>
                      <ChevronRight className="w-4 h-4 text-on-surface-variant shrink-0" />
                    </button>
                  );
                })
              )}
              {more}
            </div>
          </>
        )}

        {activeTab === 'halte' && (
          <div className="flex flex-col gap-2 overflow-y-auto custom-scroll pr-1 min-h-0">
            {filteredStops.length === 0 ? (
              <div className="rounded-xl bg-surface-container/50 border border-dashed border-outline-variant p-4 text-center text-xs text-on-surface-variant">
                {stops.length === 0
                  ? 'Memuat daftar halte & stasiun...'
                  : 'Tidak ada halte yang cocok dengan pencarian.'}
              </div>
            ) : (
              filteredStops.slice(0, rowLimit).map((s) => (
                <button
                  key={s.stop_id}
                  type="button"
                  onClick={() => {
                    flyTo(s.lon, s.lat, 15.5);
                    if (!desktop) {
                      setActiveTab('peta');
                      setSheetExpanded(false);
                    }
                  }}
                  className="w-full text-left rounded-xl bg-surface-container/50 border border-outline hover:bg-surface-container px-3 py-2.5 flex flex-col gap-1"
                >
                  <span className="font-headline text-sm font-semibold">{s.name}</span>
                  <span className="font-mono text-xs text-on-surface-variant">
                    {s.routes.slice(0, 5).join(' · ') || 'Jadwal statis tersedia'}
                  </span>
                </button>
              ))
            )}
            {more}
          </div>
        )}

        {activeTab === 'cctv' && (
          <div className="flex flex-col gap-2 overflow-y-auto custom-scroll pr-1 min-h-0 [&>button]:shrink-0">
            <div className="shrink-0 space-y-1 text-xs">
              <button type="button" aria-label="Semua kamera CCTV" aria-pressed={showAllCameras} aria-describedby="camera-help"
                onClick={() => setShowAllCameras(v => !v)}
                className="flex min-h-11 min-w-11 w-full items-center justify-between rounded-xl border border-outline px-3 font-semibold aria-pressed:bg-secondary-container aria-pressed:text-on-secondary-container">
                Semua kamera
                <span aria-hidden="true" className="font-normal">{showAllCameras ? 'Aktif' : 'Mati'}</span>
              </button>
              <p id="camera-help" className="text-on-surface-variant leading-4">
                Awalnya hanya kamera unggulan. Semua kamera mencakup titik standby dan offline.
                Kamera non-unggulan Depok diakses saat dipilih, sesuai slot transkoder yang tersedia.
              </p>
              <p role="status" aria-live="polite" aria-atomic="true" className="font-medium tabular-nums">
                {cameraStatus === 'ready' ? cameraSummary(cameras, showAllCameras) :
                  (cameraStatus === 'loading' ? 'Memuat ' : 'Gagal memuat ') +
                  (showAllCameras ? 'semua kamera.' : 'kamera unggulan.') +
                  (cameras.length ? ' Masih menampilkan daftar sebelumnya.' : '')}
              </p>
            </div>
            {filteredCameras.length === 0 ? (cameraStatus === 'ready' || cameras.length > 0) && (
              <div className="rounded-xl bg-surface-container/50 border border-dashed border-outline-variant p-4 text-center text-xs text-on-surface-variant flex flex-col items-center gap-1.5">
                <Video className="w-5 h-5 text-on-surface-variant/70" />
                <span>
                  {cameras.length === 0
                    ? 'Belum ada kamera CCTV publik terdaftar pada snapshot aktif.'
                    : 'Tidak ada kamera CCTV yang cocok dengan pencarian.'}
                </span>
              </div>
            ) : (
              filteredCameras.slice(0, rowLimit).map((cam) => (
                <button
                  key={cam.camera_id}
                  type="button"
                  onClick={() => {
                    setSelectedVehicleFallback(null);
                    setCameraId(cam.camera_id);
                    flyTo(cam.lon, cam.lat, 15.5);
                    if (!desktop) {
                      setActiveTab('peta');
                      setSheetExpanded(false);
                    }
                  }}
                  className="w-full text-left rounded-xl bg-surface-container/50 border border-outline hover:bg-surface-container px-3 py-2.5 flex items-center gap-3"
                >
                  <span className="relative w-8 h-8 rounded-lg bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
                    <Video className="w-4 h-4" />
                    <span
                      aria-hidden="true"
                      className={`absolute -top-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border-2 border-surface ${
                        cam.stream_state === 'starting'
                          ? 'bg-amber-500 animate-pulse'
                          : cam.status === 'online'
                          ? 'bg-primary'
                          : cam.status === 'standby'
                          ? 'bg-sky-400'
                          : cam.status === 'degraded'
                          ? 'bg-warning'
                          : 'bg-error'
                      }`}
                    />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="font-headline text-sm font-semibold truncate">{cam.name}</div>
                    {cam.featured === false && (
                      <span className="inline-block rounded border border-outline px-1 text-[10px] text-on-surface-variant">Non-unggulan</span>
                    )}
                    <div className="font-mono text-xs text-on-surface-variant truncate">
                      {cam.operator} ·{' '}
                      {cameraLabel(cam)}
                    </div>
                  </div>
                </button>
              ))
            )}
            {more}
          </div>
        )}
      </>
    );
  }, [drawerOpen, activeResultCount, rowLimit, searchQuery, activeTab, modeFilter, filteredRoutes,
    routes, routeCounts, selectedRouteId, filteredStops, stops, filteredCameras, cameras,
    showAllCameras, cameraStatus, desktop, flyTo]);

  return (
    <div className="relative w-full h-[100dvh] bg-map-canvas text-on-surface font-body overflow-hidden select-none">
      {/* 1. PETA FULL-BLEED */}
      <main aria-label="Peta Transit JDTrack Jabodetabek" className="absolute inset-0 w-full h-full">
        {themeReady && <TransitMap
          theme={resolvedTheme}
          routes={routes}
          stops={stops}
          patterns={patterns}
          cameras={cameras}
          trafficCorridors={trafficCorridors}
          vehicleRevision={vehicleRevision}
          animatedMapRef={animatedMapRef}
          patternMapRef={patternMapRef}
          showCctv={showCctv}
          showTraffic={showTraffic}
          showEstimated={showEstimated}
          selectedRouteId={selectedRouteId}
          selectedVehicleId={selectedVehicle?.vehicle_id ?? null}
          selectedCameraId={selectedCamera?.camera_id ?? null}
          followVehicleId={followVehicleId}
          onBreakFollow={handleBreakFollow}
          onViewportChange={sendViewport}
          onSelectVehicle={(v) => {
            setCameraId(null);
            setSelectedVehicleFallback(v);
          }}
          onSelectCamera={(cam) => {
            setSelectedVehicleFallback(null);
            setCameraId(cam.camera_id);
          }}
          mapInstanceRef={mapRef}
          onPitchChange={setMapPitch}
        />}
      </main>

      {/* 2. TOP HEALTH BAR + STATUS CHIPS */}
      <div className="fixed top-3 left-1/2 -translate-x-1/2 z-20 flex flex-col items-center gap-1.5 max-w-[calc(100vw-24px)] pointer-events-none [&>*]:pointer-events-auto">
        <header className="flex items-center gap-2 sm:gap-3 px-3 sm:px-4 py-2 rounded-full bg-surface border border-outline shadow-sm">
          <div className="flex items-center gap-1.5 pr-1">
            <span className="inline-flex items-center justify-center w-5 h-5 rounded-md bg-primary text-on-primary font-headline text-[10px] font-bold tracking-tight shrink-0">
              JD
            </span>
            <span className="font-headline text-xs sm:text-sm font-bold tracking-tight text-on-surface whitespace-nowrap">
              JDTrack
            </span>
          </div>

          <span className="h-4 w-px bg-outline-variant" />

          <div className="flex items-center gap-1.5">
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                isStreamActive ? 'bg-primary animate-pulse' : 'bg-warning'
              }`}
            />
            <span className="text-xs font-medium whitespace-nowrap">
              {streamLabel}
            </span>
          </div>

          <span className="h-4 w-px bg-outline-variant" />

          <span className="font-mono text-xs sm:text-[13px] tabular-nums whitespace-nowrap">
            {meta?.active_vehicles ?? animatedMapRef.current.size} Armada
          </span>

          <div className="hidden md:flex items-center gap-1.5">
            <span className="px-2 py-0.5 rounded-full bg-primary-container/80 border border-primary/40 text-on-primary-container font-mono text-xs tabular-nums">
              {liveCount} Live
            </span>
            <span className="px-2 py-0.5 rounded-full bg-warning-container/80 border border-dashed border-warning text-on-warning-container font-mono text-xs tabular-nums">
              {estCount} Est
            </span>
          </div>

          <span className="hidden sm:block h-4 w-px bg-outline-variant" />

          <time className="hidden sm:flex items-center gap-1 font-mono text-xs text-on-surface-variant tabular-nums whitespace-nowrap">
            {resolvedTheme === 'light' ? (
              <Sun className="w-3.5 h-3.5 text-warning" />
            ) : (
              <Moon className="w-3.5 h-3.5 text-secondary" />
            )}
            {clockLabel}
          </time>
        </header>

        {!isStreamActive && (
          <div
            role="status"
            className="flex items-center gap-2 px-3 py-1 rounded-full bg-warning-container/95 border border-warning text-on-warning-container text-[11px] sm:text-xs shadow-sm"
          >
            <WifiOff className="w-3.5 h-3.5 shrink-0" />
            <span>
              {!API_BASE
                ? 'Alamat API belum dikonfigurasi.'
                : meta?.static_version === 'offline'
                  ? 'API tidak dapat dihubungi. Mencoba lagi…'
                  : 'Feed real-time terputus. Data armada mungkin sudah tidak mutakhir.'}
            </span>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-center gap-1.5">
          {isViewportClamped && (
            <button
              type="button"
              onClick={() => mapRef.current?.zoomIn()}
              className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-surface border border-outline-variant text-on-surface-variant hover:text-on-surface text-[11px] font-medium shadow-sm transition-colors"
            >
              <ZoomIn className="w-3 h-3 text-primary shrink-0" />
              <span>Perbesar peta untuk melihat area penuh</span>
            </button>
          )}

          {isTruncated && (
            <div
              role="status"
              className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-warning-container/90 border border-warning/60 text-on-warning-container text-[11px] font-medium shadow-sm"
            >
              <AlertTriangle className="w-3 h-3 shrink-0" />
              <span>Menampilkan maks. 1.000 armada di area ini</span>
            </div>
          )}
        </div>
      </div>

      {/* 3. DESKTOP LEFT RAIL + DRAWER */}
      <aside className="hidden lg:flex fixed top-3 left-3 bottom-7 z-20 items-start gap-2 pointer-events-none">
        <nav
          aria-label="Navigasi Utama JDTrack"
          className="pointer-events-auto w-14 rounded-2xl bg-surface border border-outline shadow-sm p-1 flex flex-col gap-1"
        >
          <div className="py-1.5 flex flex-col items-center border-b border-outline mb-0.5">
            <span className="inline-flex items-center justify-center w-8 h-8 rounded-xl bg-primary text-on-primary font-headline text-xs font-bold tracking-tight">
              JD
            </span>
          </div>

          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setActiveTab(id)}
                className={`w-full py-2 rounded-xl flex flex-col items-center gap-1 transition-colors ${
                  active
                    ? 'bg-primary-container/70 text-primary border border-primary/40'
                    : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container/70'
                }`}
              >
                <Icon className="w-4 h-4" />
                <span className="text-[11px] font-medium">{label}</span>
              </button>
            );
          })}
        </nav>

        {drawerOpen && (
          <section className="pointer-events-auto w-[340px] max-h-full rounded-2xl bg-surface border border-outline shadow-sm p-4 flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <h2 className="font-headline text-sm font-semibold text-on-surface">
                {SHEET_TITLES[activeTab]}
              </h2>
              <span className="font-mono text-[11px] text-on-surface-variant tabular-nums">
                {activeResultCount} item
              </span>
            </div>
            {desktop && drawerContent}
          </section>
        )}
      </aside>

      {/* 3b. MOBILE BOTTOM SHEET (< 1024px) */}
      {drawerOpen && (
        <section
          aria-label={`Panel ${SHEET_TITLES[activeTab]}`}
          className={`lg:hidden fixed left-3 right-3 bottom-[96px] z-20 rounded-2xl bg-surface border border-outline shadow-sm flex flex-col overflow-hidden transition-[max-height] duration-200 ease-out ${
            sheetExpanded ? 'max-h-[75dvh]' : 'max-h-[46dvh]'
          }`}
        >
          {/* Drag handle + header */}
          <div
            onPointerDown={handleSheetPointerDown}
            onPointerUp={handleSheetPointerUp}
            className="touch-none px-3 pt-2 pb-2 border-b border-outline/70 flex flex-col gap-1.5 shrink-0 cursor-grab active:cursor-grabbing"
          >
            <div className="w-10 h-1 rounded-full bg-outline-variant mx-auto" />
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <h2 className="font-headline text-sm font-semibold text-on-surface truncate">
                  {SHEET_TITLES[activeTab]}
                </h2>
                <span className="px-1.5 py-0.5 rounded-full bg-surface-container border border-outline font-mono text-[10px] text-on-surface-variant tabular-nums">
                  {activeResultCount}
                </span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  aria-label={sheetExpanded ? 'Perkecil panel' : 'Perluas panel'}
                  onClick={() => setSheetExpanded((v) => !v)}
                  className="w-7 h-7 rounded-md bg-surface-container/70 border border-outline flex items-center justify-center text-on-surface-variant hover:text-on-surface"
                >
                  {sheetExpanded ? (
                    <ChevronDown className="w-4 h-4" />
                  ) : (
                    <ChevronUp className="w-4 h-4" />
                  )}
                </button>
                <button
                  type="button"
                  aria-label="Tutup panel"
                  onClick={() => {
                    setActiveTab('peta');
                    setSheetExpanded(false);
                  }}
                  className="w-7 h-7 rounded-md bg-surface-container/70 border border-outline flex items-center justify-center text-on-surface-variant hover:text-on-surface"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>

          <div className="p-3 flex flex-col gap-2.5 min-h-0 flex-1 overflow-hidden">
            {!desktop && drawerContent}
          </div>
        </section>
      )}

      {/* 4. INSPEKTOR ARMADA / CCTV */}
      <div className="fixed top-16 lg:top-3 right-3 left-3 sm:left-auto z-20 flex flex-col items-end gap-2 pointer-events-none [&>*]:pointer-events-auto">
        {selectedCamera && (
          <CctvPlayerCard camera={selectedCamera} onClose={() => setCameraId(null)} />
        )}

        {selectedVehicle && sourceMeta && delayInfo && (
          <article className="w-full sm:w-80 rounded-2xl bg-surface border border-outline shadow-sm p-4 flex flex-col gap-3">
            <header className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  style={{
                    backgroundColor: activeRoute?.color ? hexColor(activeRoute.color) : '#DC2626',
                  }}
                  className="inline-flex items-center justify-center min-w-8 h-8 px-2 rounded-md text-white font-mono text-xs font-semibold shrink-0"
                >
                  {activeRoute?.short_name ?? selectedVehicle.route_id}
                </span>
                <div className="min-w-0">
                  <h2 className="font-headline text-sm font-semibold truncate">
                    {formatTrainTitle(
                      selectedVehicle,
                      activeRoute?.long_name ?? selectedVehicle.route_id
                    )}
                    {selectedVehicle.headsign ? ` — Tujuan ${selectedVehicle.headsign}` : ''}
                  </h2>
                  <span className="font-mono text-xs text-on-surface-variant">
                    {(selectedVehicle.car_count ?? 1) > 1
                      ? `${selectedVehicle.car_count} Gerbong · ${selectedVehicle.vehicle_id}`
                      : selectedVehicle.vehicle_id}
                  </span>
                </div>
              </div>
              <button
                type="button"
                aria-label="Tutup inspektor"
                onClick={() => setSelectedVehicleFallback(null)}
                className="w-8 h-8 rounded-md bg-surface-container/70 border border-outline flex items-center justify-center text-on-surface-variant hover:text-on-surface"
              >
                <X className="w-4 h-4" />
              </button>
            </header>

            <div className="rounded-xl bg-surface-container/80 border border-outline px-3 py-2.5 flex flex-col gap-1">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-on-surface">
                <span
                  className={`w-2 h-2 rounded-full shrink-0 ${
                    selectedVehicle.status === 'STOPPED_AT' ? 'bg-warning' : 'bg-primary animate-pulse'
                  }`}
                />
                <span className="truncate">
                  {selectedVehicle.status === 'STOPPED_AT' && selectedVehicle.prev_stop_name
                    ? `Berhenti di ${withStopNoun(selectedVehicle.prev_stop_name, isSelectedRail)}`
                    : selectedVehicle.next_stop_name
                    ? `Menuju ${withStopNoun(selectedVehicle.next_stop_name, isSelectedRail)}`
                    : 'Dalam perjalanan'}
                </span>
              </div>
              {selectedVehicle.next_arrival_sec != null && selectedVehicle.eta_next_stop_sec != null && (
                <div className="font-mono text-xs text-on-surface-variant tabular-nums">
                  Tiba ~{formatClockFromSec(selectedVehicle.next_arrival_sec + selectedVehicle.delay_sec)}{' '}
                  (
                  {selectedVehicle.eta_next_stop_sec < 30
                    ? 'segera tiba'
                    : `${Math.max(1, Math.round(selectedVehicle.eta_next_stop_sec / 60))} mnt lagi`}
                  )
                </div>
              )}
            </div>

            <div className={`rounded-xl px-3 py-2 flex flex-col gap-0.5 ${sourceMeta.tone}`}>
              <div className="flex items-center gap-1.5 text-xs font-semibold">
                <Clock className="w-3.5 h-3.5 shrink-0" />
                <span>{sourceMeta.label}</span>
              </div>
              <p className="text-xs opacity-90">{sourceMeta.desc}</p>
            </div>

            <div className="flex flex-col gap-1.5">
              <button
                type="button"
                onClick={() => {
                  if (followVehicleId === selectedVehicle.vehicle_id) {
                    setFollowVehicleId(null);
                  } else {
                    setFollowVehicleId(selectedVehicle.vehicle_id);
                  }
                }}
                className={`w-full rounded-xl px-3 py-2 text-xs font-semibold flex items-center justify-center gap-2 transition-colors border ${
                  followVehicleId === selectedVehicle.vehicle_id
                    ? 'bg-secondary-container/80 text-on-secondary-container border-secondary shadow-sm'
                    : 'bg-surface-container border-outline text-on-surface hover:border-secondary hover:text-secondary'
                }`}
              >
                <Navigation
                  className={`w-3.5 h-3.5 ${
                    followVehicleId === selectedVehicle.vehicle_id ? 'fill-current' : ''
                  }`}
                />
                <span>
                  {followVehicleId === selectedVehicle.vehicle_id
                    ? 'Mengikuti Armada (Terkunci)'
                    : 'Ikuti Armada'}
                </span>
              </button>

              {nearestCamera && (
                <button
                  type="button"
                  onClick={() => {
                    setFollowVehicleId(null);
                    setCameraId(nearestCamera.camera.camera_id);
                    flyTo(nearestCamera.camera.lon, nearestCamera.camera.lat, 15.2);
                  }}
                  className="w-full rounded-xl px-3 py-1.5 text-xs font-medium flex items-center justify-between gap-2 transition-colors border border-outline bg-surface-container/70 text-on-surface hover:border-secondary hover:text-secondary"
                >
                  <span className="flex items-center gap-1.5 min-w-0">
                    <Video className="w-3.5 h-3.5 text-secondary shrink-0" />
                    <span className="truncate">CCTV Terdekat: {nearestCamera.camera.name}</span>
                  </span>
                  <span className="font-mono text-[11px] text-on-surface-variant tabular-nums shrink-0">
                    {nearestCamera.distanceM} m
                  </span>
                </button>
              )}

              <button
                type="button"
                onClick={() => {
                  if (sharingVehicleId === selectedVehicle.vehicle_id) {
                    void stopCrowdSharing(selectedVehicle.vehicle_id);
                  } else {
                    startCrowdSharing(selectedVehicle.vehicle_id);
                  }
                }}
                className={`w-full rounded-xl px-3 py-2 text-xs font-semibold flex items-center justify-center gap-2 transition-colors border ${
                  sharingVehicleId === selectedVehicle.vehicle_id
                    ? 'bg-primary text-on-primary border-primary shadow-sm'
                    : 'bg-surface-container border-outline text-on-surface hover:border-primary hover:text-primary'
                }`}
              >
                <Radio
                  className={`w-3.5 h-3.5 ${
                    sharingVehicleId === selectedVehicle.vehicle_id ? 'animate-pulse' : ''
                  }`}
                />
                <span>
                  {sharingVehicleId === selectedVehicle.vehicle_id
                    ? `Berbagi Lokasi Live${sharingRiders > 0 ? ` (${sharingRiders} penumpang)` : ''} — Berhenti`
                    : 'Saya di Armada Ini (Live)'}
                </span>
              </button>
              {sharingError && (
                <p className="text-[11px] text-error px-1">{sharingError}</p>
              )}
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div className="rounded-xl bg-surface-container/75 border border-outline p-2 flex flex-col gap-1">
                <span className="text-[11px] text-on-surface-variant">Terlambat</span>
                <span
                  className={`font-mono text-xs font-semibold tabular-nums ${delayInfo.className}`}
                >
                  {delayInfo.text}
                </span>
              </div>
              <div className="rounded-xl bg-surface-container/75 border border-outline p-2 flex flex-col gap-1">
                <span className="text-[11px] text-on-surface-variant">Kecepatan</span>
                <span className="font-mono text-xs font-semibold tabular-nums">
                  {Math.round(selectedVehicle.speed_mps * 3.6)} km/j
                </span>
              </div>
              <div className="rounded-xl bg-surface-container/75 border border-outline p-2 flex flex-col gap-1">
                <span className="text-[11px] text-on-surface-variant">Akurasi</span>
                <span className="font-mono text-xs font-semibold tabular-nums">{accuracyPct}%</span>
                <div className="w-full h-1.5 rounded-full bg-outline overflow-hidden">
                  <div
                    className={`h-full rounded-full ${
                      sourceMeta.isLive ? 'bg-primary' : 'bg-warning'
                    }`}
                    style={{ width: `${Math.min(100, accuracyPct)}%` }}
                  />
                </div>
              </div>
            </div>

            {upcomingStops.length > 0 && (
              <div className="rounded-xl bg-surface-container/50 border border-outline p-2.5 flex flex-col gap-1.5">
                <span className="text-[11px] font-medium text-on-surface-variant">
                  {isSelectedRail ? 'Stasiun berikutnya' : 'Halte berikutnya'}
                </span>
                <ul className="flex flex-col gap-1">
                  {upcomingStops.map((st, idx) => (
                    <li
                      key={st.stop_id}
                      className="flex items-center justify-between gap-2 text-xs"
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <span
                          className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                            idx === 0 ? 'bg-primary' : 'bg-outline-variant'
                          }`}
                        />
                        <span className="truncate">{st.name}</span>
                      </span>
                      <span className="font-mono text-[11px] text-on-surface-variant tabular-nums shrink-0">
                        {st.remainKm.toFixed(1)} km
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <footer className="pt-2 border-t border-outline flex items-center justify-between font-mono text-[11px] text-on-surface-variant">
              <span>Arah {Math.round(selectedVehicle.bearing)}°</span>
              <span>Update {new Date(selectedVehicle.updated_at).toLocaleTimeString('id-ID', { timeZone: 'Asia/Jakarta' })}</span>
            </footer>
          </article>
        )}
      </div>

      {/* 5. LEGENDA & KONTROL PETA */}
      <div
        className={`fixed right-3 pointer-events-none lg:[&>*]:pointer-events-auto lg:z-20 flex items-end gap-2.5 lg:bottom-7 transition-opacity ${
          drawerOpen ? 'bottom-[calc(46dvh+84px)] max-lg:opacity-0 max-lg:invisible' : 'bottom-24 z-30 [&>*]:pointer-events-auto'
        }`}
      >
        {showTraffic && (
          <aside className="flex flex-col gap-1 px-3 py-2 rounded-xl bg-surface/95 border border-outline shadow-sm text-[11px]">
            <span>Rute: warna jalur · Rel: abu-abu</span>
            <span className="flex items-center gap-1.5">
              Lalu lintas
              <span className="w-3 h-1 bg-[#22C55E]" /> Lancar
              <span className="w-3 h-1 bg-[#F59E0B]" /> Padat
              <span className="w-3 h-1 bg-[#EF4444]" /> Macet
            </span>
          </aside>
        )}
        <aside className="hidden md:flex items-center gap-4 px-4 py-2 rounded-full bg-surface border border-outline shadow-sm text-xs">
          <span className="flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-primary" /> Live GPS
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-warning/30 border border-dashed border-warning" />
            Est. Lalu Lintas
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-on-surface-variant/30 border border-dashed border-on-surface-variant" />
            Est. Jadwal
          </span>
          <button
            type="button"
            onClick={() => setShowTraffic((v) => !v)}
            className={`flex items-center gap-1 ${
              showTraffic ? 'text-primary font-medium' : 'text-on-surface-variant line-through'
            }`}
          >
            <Activity className="w-3.5 h-3.5" /> Lalu Lintas
          </button>
          <button
            type="button"
            onClick={() => setShowCctv((v) => !v)}
            className={`flex items-center gap-1 ${
              showCctv ? 'text-secondary font-medium' : 'text-on-surface-variant line-through'
            }`}
          >
            <Video className="w-3.5 h-3.5" /> CCTV
          </button>
        </aside>

        <div className="relative flex flex-col items-center p-1 gap-1 rounded-2xl bg-surface border border-outline shadow-sm">
          {themeReady && <MapTools counts={meta?.counts_by_source} mapRef={mapRef} theme={chooseTheme} traffic={setShowTraffic} breakFollow={handleBreakFollow} />}
          <button
            type="button"
            aria-label="Toggle tampilan 2D atau 3D"
            title={Math.round(mapPitch) > 0 ? 'Kembali ke 2D' : 'Aktifkan 3D'}
            onClick={() => {
              const map = mapRef.current;
              if (!map) return;
              const is3d = map.getPitch() > 0;
              map.easeTo({ pitch: is3d ? 0 : 52, zoom: is3d ? map.getZoom() : Math.max(15, map.getZoom()), duration: 650 });
            }}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-primary hover:bg-surface-container font-mono text-[10px] font-bold"
          >{mapPitch > 0 ? '2D' : '3D'}</button>
          <button
            type="button"
            aria-label="Reset orientasi utara"
            title="Reset orientasi utara"
            onClick={() => mapRef.current?.easeTo({ bearing: 0, pitch: 0, duration: 500 })}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-primary hover:bg-surface-container"
          ><Compass className="w-4 h-4" /></button>
          <button
            type="button"
            aria-label="Perbesar peta"
            onClick={() => mapRef.current?.zoomIn()}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-on-surface hover:bg-surface-container"
          >
            <Plus className="w-4 h-4" />
          </button>
          <button
            type="button"
            aria-label="Perkecil peta"
            onClick={() => mapRef.current?.zoomOut()}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-on-surface hover:bg-surface-container"
          >
            <Minus className="w-4 h-4" />
          </button>
          <span className="w-5 h-px bg-outline" />
          <button
            type="button"
            aria-label="Lokasi saya"
            onClick={locateMe}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-primary hover:bg-surface-container"
          >
            <Crosshair className="w-4 h-4" />
          </button>
          <button
            type="button"
            aria-label="Tampilkan atau sembunyikan lapisan lalu lintas"
            aria-pressed={showTraffic}
            title={showTraffic ? 'Sembunyikan Lalu Lintas' : 'Tampilkan Lalu Lintas'}
            onClick={() => setShowTraffic((v) => !v)}
            className={`w-8 h-8 rounded-lg flex items-center justify-center hover:bg-surface-container ${
              showTraffic ? 'text-primary' : 'text-on-surface-variant'
            }`}
          >
            <Activity className="w-4 h-4" />
          </button>
          <button
            type="button"
            aria-label="Tampilkan atau sembunyikan armada estimasi"
            title={showEstimated ? 'Sembunyikan Estimasi' : 'Tampilkan Estimasi'}
            onClick={() => setShowEstimated((v) => !v)}
            className={`w-8 h-8 rounded-lg flex items-center justify-center hover:bg-surface-container ${
              showEstimated ? 'text-on-surface-variant' : 'text-warning'
            }`}
          >
            <Layers className="w-4 h-4" />
          </button>
          <span className="w-5 h-px bg-outline" />
          <button
            type="button"
            onClick={cyclePreference}
            title={`Tema: ${
              preference === 'auto'
                ? 'Otomatis (Ikut Jam WIB)'
                : preference === 'light'
                ? 'Selalu Siang'
                : 'Selalu Malam'
            }`}
            aria-label="Ubah mode tema: Auto, Siang, Malam"
            className="w-8 h-8 rounded-lg flex items-center justify-center text-on-surface-variant hover:text-on-surface hover:bg-surface-container"
          >
            {preference === 'auto' ? (
              <SunMoon className="w-4 h-4 text-primary" />
            ) : preference === 'light' ? (
              <Sun className="w-4 h-4 text-warning" />
            ) : (
              <Moon className="w-4 h-4 text-secondary" />
            )}
          </button>
        </div>
      </div>

      {/* 6. BOTTOM NAV MOBILE */}
      <nav
        aria-label="Navigasi Mobile JDTrack"
        className="lg:hidden fixed bottom-7 left-3 right-3 z-20 h-14 rounded-2xl bg-surface border border-outline shadow-sm grid grid-cols-4 p-1"
      >
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => handleMobileTabClick(id)}
              className={`rounded-xl flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium ${
                active ? 'bg-primary-container/70 text-primary' : 'text-on-surface-variant'
              }`}
            >
              <Icon className="w-4 h-4" />
              <span>{label}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}

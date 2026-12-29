'use client';

import { useEffect, useMemo, useRef } from 'react';
import maplibregl, { type GeoJSONSource, type Map as MapLibreMap } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import {
  buildFovConePolygon,
  buildTrainCarFeatures,
  haversineDistanceM,
  sampleDistanceAt,
  samplePositionAt,
  type AnimatedVehicle,
} from '@/lib/polylineAnim';
import type {
  CctvCamera,
  PatternItem,
  PatternPoint,
  RouteItem,
  StopItem,
  TrafficCorridor,
  VehicleState,
} from '@/types/transit';

const POSITRON = 'https://tiles.openfreemap.org/styles/positron';
const DARK = 'https://tiles.openfreemap.org/styles/dark';

const STYLE_LIGHT = process.env.NEXT_PUBLIC_MAP_STYLE_LIGHT ?? POSITRON;
const STYLE_DARK = process.env.NEXT_PUBLIC_MAP_STYLE_DARK ?? DARK;
const isOpenFreeMap = (theme: 'light' | 'dark') =>
  [POSITRON, DARK].includes(theme === 'dark' ? STYLE_DARK : STYLE_LIGHT);

const TEXT_FONT = ['Noto Sans Regular'];

interface TransitMapProps {
  theme: 'light' | 'dark';
  routes: RouteItem[];
  stops: StopItem[];
  patterns: PatternItem[];
  cameras: CctvCamera[];
  trafficCorridors: TrafficCorridor[];
  vehicleRevision: number;
  animatedMapRef: React.MutableRefObject<Map<string, AnimatedVehicle>>;
  patternMapRef: React.MutableRefObject<Map<string, PatternPoint[]>>;
  showCctv: boolean;
  showTraffic: boolean;
  showEstimated: boolean;
  selectedRouteId: string | null;
  selectedVehicleId: string | null;
  selectedCameraId: string | null;
  followVehicleId: string | null;
  onBreakFollow: () => void;
  onViewportChange: (bbox: [number, number, number, number], zoom: number) => void;
  onSelectVehicle: (vehicle: VehicleState) => void;
  onSelectCamera: (camera: CctvCamera) => void;
  mapInstanceRef: React.MutableRefObject<MapLibreMap | null>;
  onPitchChange?: (pitch: number) => void;
}

const isEstimated = (s: VehicleState['source']) =>
  s === 'schedule_traffic_sim' || s === 'schedule_sim';

export function TransitMap({
  theme,
  routes,
  stops,
  patterns,
  cameras,
  trafficCorridors,
  vehicleRevision,
  animatedMapRef,
  patternMapRef,
  showCctv,
  showTraffic,
  showEstimated,
  selectedRouteId,
  selectedVehicleId,
  selectedCameraId,
  followVehicleId,
  onBreakFollow,
  onViewportChange,
  onSelectVehicle,
  onSelectCamera,
  mapInstanceRef,
  onPitchChange,
}: TransitMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const currentStyleRef = useRef<'light' | 'dark'>(theme);

  // Explicit refs so map listeners (including `style.load` on theme swap) never read stale closures
  const routesRef = useRef<RouteItem[]>(routes);
  const stopsRef = useRef<StopItem[]>(stops);
  const patternsRef = useRef<PatternItem[]>(patterns);
  const camerasRef = useRef<CctvCamera[]>(cameras);
  const trafficCorridorsRef = useRef<TrafficCorridor[]>(trafficCorridors);
  const selectedRouteIdRef = useRef<string | null>(selectedRouteId);
  const selectedVehicleIdRef = useRef<string | null>(selectedVehicleId);
  const selectedCameraIdRef = useRef<string | null>(selectedCameraId);
  const followVehicleIdRef = useRef<string | null>(followVehicleId);
  const onBreakFollowRef = useRef<() => void>(onBreakFollow);
  const lastFollowPanMsRef = useRef<number>(0);
  const showCctvRef = useRef<boolean>(showCctv);
  const showTrafficRef = useRef<boolean>(showTraffic);
  const showEstimatedRef = useRef<boolean>(showEstimated);
  const onViewportChangeRef = useRef(onViewportChange);
  const onSelectVehicleRef = useRef(onSelectVehicle);
  const onSelectCameraRef = useRef(onSelectCamera);

  const routeLookupRef = useRef<Map<string, RouteItem>>(new Map());
  const cameraLookupRef = useRef<Map<string, CctvCamera>>(new Map());

  routesRef.current = routes;
  stopsRef.current = stops;
  patternsRef.current = patterns;
  camerasRef.current = cameras;
  trafficCorridorsRef.current = trafficCorridors;
  selectedRouteIdRef.current = selectedRouteId;
  selectedVehicleIdRef.current = selectedVehicleId;
  selectedCameraIdRef.current = selectedCameraId;
  followVehicleIdRef.current = followVehicleId;
  onBreakFollowRef.current = onBreakFollow;
  showCctvRef.current = showCctv;
  showTrafficRef.current = showTraffic;
  showEstimatedRef.current = showEstimated;
  onViewportChangeRef.current = onViewportChange;
  onSelectVehicleRef.current = onSelectVehicle;
  onSelectCameraRef.current = onSelectCamera;

  routeLookupRef.current = useMemo(() => new Map(routes.map((r) => [r.route_id, r])), [routes]);
  cameraLookupRef.current = useMemo(() => new Map(cameras.map((c) => [c.camera_id, c])), [cameras]);

  const buildRouteGeoJson = (): GeoJSON.FeatureCollection => {
    return {
      type: 'FeatureCollection',
      features: patternsRef.current.map((p) => {
        const route = routeLookupRef.current.get(p.route_id);
        const rawColor = route?.color ?? '#3B82F6';
        return {
          type: 'Feature',
          properties: {
            route_id: p.route_id,
            mode_category: route?.mode_category ?? 'mixed',
            color: rawColor.startsWith('#') ? rawColor : `#${rawColor}`,
          },
          geometry: {
            type: 'LineString',
            coordinates: p.points.map((pt) => [pt.lon, pt.lat]),
          },
        };
      }),
    };
  };

  const buildRailStopsGeoJson = (): GeoJSON.FeatureCollection => {
    const railStopIds = new Set<string>();
    for (const p of patternsRef.current) {
      const route = routeLookupRef.current.get(p.route_id);
      if (route?.mode_category !== 'rail') continue;
      for (const s of p.stops ?? []) {
        railStopIds.add(s.stop_id);
      }
    }

    const seenNames = new Set<string>();
    const features: GeoJSON.Feature[] = [];
    for (const stop of stopsRef.current) {
      if (!railStopIds.has(stop.stop_id)) continue;
      const key = stop.name.trim().toLowerCase();
      if (seenNames.has(key)) continue;
      seenNames.add(key);
      features.push({
        type: 'Feature',
        properties: { stop_id: stop.stop_id, name: stop.name },
        geometry: { type: 'Point', coordinates: [stop.lon, stop.lat] },
      });
    }
    return { type: 'FeatureCollection', features };
  };

  const buildCameraConesGeoJson = (): GeoJSON.FeatureCollection => ({
    type: 'FeatureCollection',
    features: camerasRef.current
      .filter((c) => typeof c.bearing === 'number' && Number.isFinite(c.bearing))
      .map((c) => ({
        type: 'Feature',
        properties: {
          camera_id: c.camera_id,
          selected: c.camera_id === selectedCameraIdRef.current ? 1 : 0,
          status: c.status,
        },
        geometry: {
          type: 'Polygon',
          coordinates: [buildFovConePolygon(c.lon, c.lat, c.bearing as number, 145, 56, 7)],
        },
      })),
  });

  const buildCameraGeoJson = (): GeoJSON.FeatureCollection => ({
    type: 'FeatureCollection',
    features: camerasRef.current.map((c) => ({
      type: 'Feature',
      properties: {
        camera_id: c.camera_id,
        name: c.name,
        status: c.status,
        visual_status: c.stream_state === 'starting' ? 'starting' : c.status,
      },
      geometry: { type: 'Point', coordinates: [c.lon, c.lat] },
    })),
  });

  const buildTrafficGeoJson = (): GeoJSON.FeatureCollection => ({
    type: 'FeatureCollection',
    features: trafficCorridorsRef.current
      .filter((c) => c.coords.length >= 2 && Number.isFinite(c.congestion_ratio))
      .map((c) => ({
        type: 'Feature',
        properties: {
          corridor_id: c.corridor_id,
          name: c.name,
          congestion_ratio: c.congestion_ratio,
          source: c.source,
        },
        geometry: {
          type: 'LineString',
          coordinates: c.coords,
        },
      })),
  });

  const attachCustomLayers = (map: MapLibreMap, activeTheme: 'light' | 'dark') => {
    const isDark = activeTheme === 'dark';
    const cctvVis = showCctvRef.current ? 'visible' : 'none';
    map.setSky({
      'sky-color': isDark ? '#050811' : '#BAE6FD',
      'horizon-color': isDark ? '#0F172A' : '#F0F9FF',
      'fog-color': isDark ? '#0F172A' : '#F0F9FF',
      'sky-horizon-blend': 0.35,
      'horizon-fog-blend': 0.2,
      'fog-ground-blend': 0.15,
    });
    // Only tint known basemap layers, once per style load.
    const styleUrl = activeTheme === 'dark' ? STYLE_DARK : STYLE_LIGHT;
    if (isOpenFreeMap(activeTheme) || styleUrl.startsWith('https://basemaps.cartocdn.com/gl/')) {
      const palette = [
        ['background', 'background-color', isDark ? '#111b29' : '#f2f4f5'],
        ['water', 'fill-color', isDark ? '#0a3448' : '#b9deef'],
        ['road_mot_fill_noramp', 'line-color', isDark ? '#485668' : '#fffaf0'],
        ['highway_motorway_inner', 'line-color', isDark ? '#485668' : '#fffaf0'],
      ];
      for (const [id, property, color] of palette) {
        if (map.getLayer(id)) map.setPaintProperty(id, property, color);
      }
    }
    const buildingLayerId = 'jdtrack-3d-buildings';
    // Each style has its own label IDs. Resolve the anchor again on every style.load.
    const firstLabel = map.getStyle().layers.find(
      (layer) => layer.type === 'symbol' && Boolean(layer.layout?.['text-field'])
    )?.id;
    for (const layer of map.getStyle().layers) {
      if (layer.type === 'fill-extrusion' && layer.id !== buildingLayerId) {
        map.setLayoutProperty(layer.id, 'visibility', 'none');
      }
    }
    if (!map.getLayer(buildingLayerId) && map.getSource('openmaptiles')) {
      map.addLayer({
        id: buildingLayerId,
        type: 'fill-extrusion',
        source: 'openmaptiles',
        'source-layer': 'building',
        minzoom: 14.5,
        filter: ['all', ['!=', ['get', 'hide_3d'], true]],
        paint: {
          'fill-extrusion-color': isDark ? '#26364D' : '#A7B6C7',
          'fill-extrusion-height': [
            'interpolate', ['linear'], ['zoom'], 14.5, 0, 15.2,
            ['to-number', ['coalesce', ['get', 'render_height'], ['get', 'height'], 12], 12],
          ],
          'fill-extrusion-base': [
            'to-number', ['coalesce', ['get', 'render_min_height'], ['get', 'min_height'], 0], 0,
          ],
          'fill-extrusion-opacity': ['interpolate', ['linear'], ['zoom'], 14.5, 0, 15.2, 0.82],
        },
      }, firstLabel);
    } else if (map.getLayer(buildingLayerId)) {
      map.setPaintProperty(buildingLayerId, 'fill-extrusion-color', isDark ? '#26364D' : '#A7B6C7');
    }
    const trafficVis = showTrafficRef.current ? 'visible' : 'none';
    const estVis = showEstimatedRef.current ? 'visible' : 'none';

    // 0. Arterial live traffic corridors (underneath transit routes & vehicles)
    if (!map.getSource('traffic-corridors-src')) {
      map.addSource('traffic-corridors-src', { type: 'geojson', data: buildTrafficGeoJson() });
      map.addLayer({
        id: 'traffic-corridors-line',
        type: 'line',
        source: 'traffic-corridors-src',
        layout: {
          'line-cap': 'round',
          'line-join': 'round',
          visibility: trafficVis,
        },
        paint: {
          'line-color': [
            'case',
            ['>=', ['to-number', ['get', 'congestion_ratio'], 0], 0.75],
            '#22C55E',
            ['>=', ['to-number', ['get', 'congestion_ratio'], 0], 0.45],
            '#F59E0B',
            '#EF4444',
          ],
          'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1, 12, 1.6, 16, 4.5],
          'line-opacity': ['interpolate', ['linear'], ['zoom'], 12, isDark ? 0.35 : 0.4, 16, isDark ? 0.58 : 0.65],
        },
      }, firstLabel);
    }

    // 1. Routes (Road lines + clean grey Rail corridors)
    if (!map.getSource('routes-src')) {
      map.addSource('routes-src', { type: 'geojson', promoteId: 'route_id', data: buildRouteGeoJson() });
      if (selectedRouteIdRef.current) {
        map.setFeatureState({ source: 'routes-src', id: selectedRouteIdRef.current }, { highlighted: true });
      }

      // Road routes (non-rail)
      map.addLayer({
        id: 'routes-casing',
        type: 'line',
        source: 'routes-src',
        filter: ['!=', ['get', 'mode_category'], 'rail'],
        paint: {
          'line-color': isDark ? '#0B101B' : '#FFFFFF',
          'line-width': ['case', ['boolean', ['feature-state', 'highlighted'], false], 6, 2.2],
          'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 0.9, 0.16],
        },
      }, firstLabel);
      map.addLayer({
        id: 'routes-line',
        type: 'line',
        source: 'routes-src',
        filter: ['!=', ['get', 'mode_category'], 'rail'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-width': ['case', ['boolean', ['feature-state', 'highlighted'], false], 4, 1.2],
          'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 1, isDark ? 0.29 : 0.23],
        },
      }, firstLabel);

      // Clean grey railway tracks
      map.addLayer({
        id: 'routes-rail-casing',
        type: 'line',
        source: 'routes-src',
        filter: ['==', ['get', 'mode_category'], 'rail'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': isDark ? '#1E293B' : '#CBD5E1',
          'line-width': ['case', ['boolean', ['feature-state', 'highlighted'], false], 6.5, 2.8],
          'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 0.9, 0.4],
        },
      }, firstLabel);
      map.addLayer({
        id: 'routes-rail',
        type: 'line',
        source: 'routes-src',
        filter: ['==', ['get', 'mode_category'], 'rail'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': [
            'case',
            ['boolean', ['feature-state', 'highlighted'], false],
            ['get', 'color'],
            isDark ? '#b4b5ec' : '#52548a',
          ],
          'line-width': ['case', ['boolean', ['feature-state', 'highlighted'], false], 4, 1.8],
          'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 0.95, 0.6],
        },
      }, firstLabel);
    }

    // 2. Rail station circles & labels
    if (!map.getSource('stops-rail-src')) {
      map.addSource('stops-rail-src', { type: 'geojson', data: buildRailStopsGeoJson() });

      map.addLayer({
        id: 'stops-rail',
        type: 'circle',
        source: 'stops-rail-src',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 2.25, 13, 4, 16, 6],
          'circle-color': '#FFFFFF',
          'circle-stroke-color': isDark ? '#475569' : '#334155',
          'circle-stroke-width': 2,
        },
      });

      map.addLayer({
        id: 'stops-rail-label',
        type: 'symbol',
        source: 'stops-rail-src',
        minzoom: 11.2,
        layout: {
          'text-field': ['get', 'name'],
          'text-font': TEXT_FONT,
          'text-size': ['interpolate', ['linear'], ['zoom'], 11.2, 10, 14, 11.5],
          'text-offset': [0, 0.95],
          'text-anchor': 'top',
          'text-optional': true,
        },
        paint: {
          'text-color': isDark ? '#CBD5E1' : '#334155',
          'text-halo-color': isDark ? '#0B101B' : '#FFFFFF',
          'text-halo-width': 1.5,
        },
      });
    }

    // 3. CCTV directional viewshed / FOV cones (beneath camera dots)
    if (!map.getSource('cctv-cones-src')) {
      map.addSource('cctv-cones-src', {
        type: 'geojson',
        data: buildCameraConesGeoJson(),
      });

      map.addLayer({
        id: 'cctv-cones-fill',
        type: 'fill',
        source: 'cctv-cones-src',
        minzoom: 12.6,
        layout: { visibility: cctvVis },
        paint: {
          'fill-color': [
            'case',
            ['==', ['get', 'selected'], 1],
            '#06B6D4',
            isDark ? '#22D3EE' : '#0891B2',
          ],
          'fill-opacity': ['case', ['==', ['get', 'selected'], 1], 0.3, 0.14],
        },
      });

      map.addLayer({
        id: 'cctv-cones-outline',
        type: 'line',
        source: 'cctv-cones-src',
        minzoom: 12.6,
        layout: { visibility: cctvVis },
        paint: {
          'line-color': isDark ? '#22D3EE' : '#0891B2',
          'line-width': ['case', ['==', ['get', 'selected'], 1], 1.6, 0.9],
          'line-opacity': ['case', ['==', ['get', 'selected'], 1], 0.75, 0.35],
        },
      });
    }

    // 3b. Clustered CCTV layer
    if (!map.getSource('cctv-src')) {
      map.addSource('cctv-src', {
        type: 'geojson',
        data: buildCameraGeoJson(),
        cluster: true,
        clusterMaxZoom: 14,
        clusterRadius: 48,
      });

      map.addLayer({
        id: 'cctv-clusters',
        type: 'circle',
        source: 'cctv-src',
        filter: ['has', 'point_count'],
        layout: { visibility: cctvVis },
        paint: {
          'circle-color': isDark ? '#003640' : '#CFFAFE',
          'circle-stroke-color': isDark ? '#06B6D4' : '#0891B2',
          'circle-stroke-width': 2,
          'circle-radius': ['step', ['to-number', ['get', 'point_count'], 0], 14, 10, 17, 30, 20],
        },
      });

      map.addLayer({
        id: 'cctv-cluster-count',
        type: 'symbol',
        source: 'cctv-src',
        filter: ['has', 'point_count'],
        layout: {
          visibility: cctvVis,
          'text-field': ['get', 'point_count_abbreviated'],
          'text-font': TEXT_FONT,
          'text-size': 11,
        },
        paint: { 'text-color': isDark ? '#ACEDFF' : '#155E75' },
      });

      map.addLayer({
        id: 'cctv-points',
        type: 'circle',
        source: 'cctv-src',
        filter: ['!', ['has', 'point_count']],
        layout: { visibility: cctvVis },
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 4, 13, 5.5, 16, 7],
          'circle-color': [
            'match',
            ['get', 'visual_status'],
            'offline', '#7F1D1D',
            'starting', '#78350F',
            'standby', '#0C4A6E',
            isDark ? '#003640' : '#FFFFFF',
          ],
          'circle-stroke-color': [
            'match',
            ['get', 'visual_status'],
            'offline', '#EF4444',
            'starting', '#F59E0B',
            'standby', '#38BDF8',
            isDark ? '#06B6D4' : '#0891B2',
          ],
          'circle-stroke-width': 2.5,
        },
      });
    }

    // 4. Clean road transit dots (BRT / Feeder buses)
    if (!map.getSource('vehicles-src')) {
      map.addSource('vehicles-src', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });

      map.addLayer({
        id: 'vehicles-selected-halo',
        type: 'circle',
        source: 'vehicles-src',
        filter: ['==', ['get', 'selected'], 1],
        paint: {
          'circle-radius': 14,
          'circle-color': ['get', 'color'],
          'circle-opacity': 0.25,
          'circle-stroke-width': 1.5,
          'circle-stroke-color': ['get', 'color'],
        },
      });

      // Subtle dashed/faint outer ring to honestly distinguish estimated road buses without text clutter
      map.addLayer({
        id: 'buses-est-ring',
        type: 'circle',
        source: 'vehicles-src',
        minzoom: 12.5,
        filter: ['==', ['get', 'is_live'], 0],
        layout: { visibility: estVis },
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 12.5, 7.5, 16, 11],
          'circle-color': 'transparent',
          'circle-stroke-width': 1,
          'circle-stroke-opacity': 0.45,
          'circle-stroke-color': ['get', 'color'],
        },
      });

      map.addLayer({
        id: 'buses-dot',
        type: 'circle',
        source: 'vehicles-src',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 2.5, 13, 4.75, 16, 7.5],
          'circle-color': ['get', 'color'],
          'circle-opacity': ['case', ['==', ['get', 'is_live'], 1], 1, 0.88],
          'circle-stroke-color': '#FFFFFF',
          'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 10, 1, 13, 1.5],
        },
      });
    }

    // 5. Articulated multi-car rail consists & KA labels
    if (!map.getSource('trains-src')) {
      map.addSource('trains-src', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });

      map.addLayer({
        id: 'trains-selected-halo',
        type: 'line',
        source: 'trains-src',
        filter: ['all', ['==', ['geometry-type'], 'LineString'], ['==', ['get', 'selected'], 1]],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-opacity': 0.28,
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, 12, 13, 16, 16, 22],
        },
      });

      map.addLayer({
        id: 'trains-casing',
        type: 'line',
        source: 'trains-src',
        filter: ['==', ['geometry-type'], 'LineString'],
        layout: { 'line-cap': 'butt', 'line-join': 'round' },
        paint: {
          'line-color': isDark ? '#020617' : '#0F172A',
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, 5.0, 13, 7.2, 16, 10.8],
          'line-opacity': 0.95,
        },
      });

      map.addLayer({
        id: 'trains-body',
        type: 'line',
        source: 'trains-src',
        filter: ['==', ['geometry-type'], 'LineString'],
        layout: { 'line-cap': 'butt', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-opacity': ['case', ['==', ['get', 'is_live'], 1], 1, 0.94],
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, 3.0, 13, 4.8, 16, 7.6],
        },
      });

      map.addLayer({
        id: 'trains-label',
        type: 'symbol',
        source: 'trains-src',
        filter: ['==', ['geometry-type'], 'Point'],
        layout: {
          'text-field': ['get', 'train_label'],
          'text-font': TEXT_FONT,
          'text-size': ['interpolate', ['linear'], ['zoom'], 10.5, 10, 14, 12],
          'text-offset': [0.85, -0.55],
          'text-anchor': 'left',
          'text-allow-overlap': false,
        },
        paint: {
          'text-color': isDark ? '#F8FAFC' : '#0F172A',
          'text-halo-color': isDark ? '#0B101B' : '#FFFFFF',
          'text-halo-width': 1.8,
        },
      });
    }
  };

  // Initialize MapLibre once
  useEffect(() => {
    if (!containerRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: currentStyleRef.current === 'dark' ? STYLE_DARK : STYLE_LIGHT,
      center: [106.8272, -6.1920], // Central Jakarta corridor (Bundaran HI / Gondangdia / Menteng)
      zoom: 12.6,
      maxPitch: 65,
      pixelRatio: Math.min(window.devicePixelRatio, 1.5),
      attributionControl: false,
    });
    mapInstanceRef.current = map;

    const emitBounds = () => {
      const b = map.getBounds();
      onViewportChangeRef.current(
        [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()],
        map.getZoom()
      );
    };

    map.on('style.load', () => attachCustomLayers(map, currentStyleRef.current));
    map.on('load', emitBounds);
    map.on('moveend', emitBounds);
    map.on('pitchend', () => onPitchChange?.(map.getPitch()));

    const handleBreakFollow = (e: { originalEvent?: unknown }) => {
      if (e.originalEvent && followVehicleIdRef.current !== null) {
        onBreakFollowRef.current();
      }
    };
    map.on('dragstart', handleBreakFollow);
    map.on('pitchstart', handleBreakFollow);
    map.on('wheel', handleBreakFollow);

    map.on('click', 'cctv-clusters', async (e) => {
      const feature = e.features?.[0];
      const clusterId = feature?.properties?.cluster_id;
      const src = map.getSource('cctv-src') as GeoJSONSource | undefined;
      if (!src || clusterId === undefined || feature?.geometry.type !== 'Point') return;
      const zoom = await src.getClusterExpansionZoom(clusterId);
      map.easeTo({ center: feature.geometry.coordinates as [number, number], zoom });
    });

    map.on('click', 'cctv-points', (e) => {
      const cameraId = e.features?.[0]?.properties?.camera_id;
      const cam = cameraLookupRef.current.get(cameraId);
      if (cam) onSelectCameraRef.current(cam);
    });

    const handleVehicleClick = (e: maplibregl.MapLayerMouseEvent) => {
      const id = e.features?.[0]?.properties?.vehicle_id;
      const entry = animatedMapRef.current.get(id);
      if (entry) onSelectVehicleRef.current(entry.state);
    };

    const interactiveVehicleLayers = ['buses-dot', 'trains-body', 'trains-casing', 'trains-label'];
    for (const layerId of interactiveVehicleLayers) {
      map.on('click', layerId, handleVehicleClick);
    }

    for (const layerId of ['cctv-clusters', 'cctv-points', ...interactiveVehicleLayers]) {
      map.on('mouseenter', layerId, () => {
        map.getCanvas().style.cursor = 'pointer';
      });
      map.on('mouseleave', layerId, () => {
        map.getCanvas().style.cursor = '';
      });
    }

    return () => {
      map.remove();
      mapInstanceRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Full basemap swap when theme changes so `style.load` cleanly rebuilds all custom layers
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || currentStyleRef.current === theme) return;
    currentStyleRef.current = theme;
    map.setStyle(theme === 'dark' ? STYLE_DARK : STYLE_LIGHT, { diff: false });
  }, [theme, mapInstanceRef]);

  // Custom styles retain MapLibre's source-provided credits.
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || isOpenFreeMap(theme)) return;
    const credits = new maplibregl.AttributionControl({
      compact: false,
      customAttribution: '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>',
    });
    map.addControl(credits, 'bottom-left');
    return () => {
      if (mapInstanceRef.current) map.removeControl(credits);
    };
  }, [theme, mapInstanceRef]);

  // Sync routes, rail stops & cameras GeoJSON sources
  useEffect(() => {
    const map = mapInstanceRef.current;
    (map?.getSource('routes-src') as GeoJSONSource | undefined)?.setData(buildRouteGeoJson());
    (map?.getSource('stops-rail-src') as GeoJSONSource | undefined)?.setData(buildRailStopsGeoJson());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [patterns, routes, stops]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !selectedRouteId) return;
    const target = { source: 'routes-src', id: selectedRouteId };
    if (map.getSource(target.source)) map.setFeatureState(target, { highlighted: true });
    return () => {
      if (mapInstanceRef.current && map.getSource(target.source)) map.removeFeatureState(target, 'highlighted');
    };
  }, [selectedRouteId, mapInstanceRef]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    (map?.getSource('cctv-src') as GeoJSONSource | undefined)?.setData(buildCameraGeoJson());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameras]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    (map?.getSource('cctv-cones-src') as GeoJSONSource | undefined)?.setData(
      buildCameraConesGeoJson()
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameras, selectedCameraId]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !followVehicleId) return;
    const entry = animatedMapRef.current.get(followVehicleId);
    if (!entry) return;
    const pos = samplePositionAt(entry, patternMapRef.current, performance.now());
    lastFollowPanMsRef.current = performance.now();
    map.easeTo({
      center: [pos.lon, pos.lat],
      zoom: Math.max(map.getZoom(), 14.2),
      duration: 450,
    });
  }, [followVehicleId, animatedMapRef, patternMapRef, mapInstanceRef]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    (map?.getSource('traffic-corridors-src') as GeoJSONSource | undefined)?.setData(
      buildTrafficGeoJson()
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trafficCorridors]);

  // Toggle layer visibility
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;
    const cctvVis = showCctv ? 'visible' : 'none';
    for (const id of [
      'cctv-cones-fill',
      'cctv-cones-outline',
      'cctv-clusters',
      'cctv-cluster-count',
      'cctv-points',
    ]) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', cctvVis);
    }
    if (map.getLayer('traffic-corridors-line')) {
      map.setLayoutProperty('traffic-corridors-line', 'visibility', showTraffic ? 'visible' : 'none');
    }
    if (map.getLayer('buses-est-ring')) {
      map.setLayoutProperty('buses-est-ring', 'visibility', showEstimated ? 'visible' : 'none');
    }
  }, [showCctv, showTraffic, showEstimated, mapInstanceRef]);

  const dirty = useRef(true);
  useEffect(() => {
    dirty.current = true;
  }, [routes, patterns, selectedVehicleId, selectedRouteId, showEstimated, followVehicleId, vehicleRevision]);

  // Limit worker uploads independently of the display refresh rate and camera movement.
  useEffect(() => {
    let rafId = 0;
    let lastFrame = -Infinity;
    let moving = false;
    let hadBuses = false;
    let hadTrains = false;
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const invalidate = () => { dirty.current = true; };
    const instance = mapInstanceRef.current;
    instance?.on('style.load', invalidate);
    instance?.on('zoom', invalidate);
    motion.addEventListener('change', invalidate);

    const tick = (nowMs: number) => {
      rafId = window.requestAnimationFrame(tick);
      if ((!dirty.current && !moving) || nowMs - lastFrame < 50) return;
      const map = mapInstanceRef.current;
      const busSrc = map?.getSource('vehicles-src') as GeoJSONSource | undefined;
      const trainSrc = map?.getSource('trains-src') as GeoJSONSource | undefined;

      if (map && busSrc?.loaded() && trainSrc?.loaded()) {
        lastFrame = nowMs;
        dirty.current = false;
        moving = false;
        const zoom = map.getZoom();
        const showEst = showEstimatedRef.current;
        const selRoute = selectedRouteIdRef.current;
        const selVehicle = selectedVehicleIdRef.current;

        const busFeatures: GeoJSON.Feature[] = [];
        const trainFeatures: GeoJSON.Feature[] = [];
        const followId = followVehicleIdRef.current;
        let followPos: [number, number] | null = null;

        for (const entry of animatedMapRef.current.values()) {
          const v = entry.state;
          const est = isEstimated(v.source);
          if (!showEst && est) continue;
          if (selRoute && v.route_id !== selRoute) continue;

          // Reduced motion displays each reported position without extrapolation.
          const sample = motion.matches ? { ...entry, blendOffsetM: 0 } : entry;
          const at = motion.matches ? entry.receivedAtMs : nowMs;
          if (!motion.matches && entry.baseDistM !== null && patternMapRef.current.has(v.pattern_id)
              && nowMs - entry.receivedAtMs < 12_000
              && (entry.blendOffsetM !== 0 || (v.status !== 'STOPPED_AT' && v.speed_mps > 0.05))) {
            moving = true;
          }
          if (followId && v.vehicle_id === followId) {
            const p = samplePositionAt(sample, patternMapRef.current, at);
            followPos = [p.lon, p.lat];
          }

          const route = routeLookupRef.current.get(v.route_id);
          const color = route?.color ?? '#DC2626';
          const modeCategory = v.mode_category ?? route?.mode_category ?? 'mixed';
          const isSelected = v.vehicle_id === selVehicle ? 1 : 0;
          const isLive = est ? 0 : 1;

          if (modeCategory === 'rail') {
            const pts = patternMapRef.current.get(v.pattern_id);
            const headDist = sampleDistanceAt(sample, patternMapRef.current, at);
            if (pts && pts.length >= 2 && headDist !== null) {
              const carCount = Math.max(1, v.car_count ?? 6);
              const carLengthM = Math.max(8, v.car_length_m ?? 20);
              const trainLabel = v.train_number ?? route?.short_name ?? v.route_id;
              const { carFeatures, labelPoint } = buildTrainCarFeatures(
                headDist,
                pts,
                carCount,
                carLengthM,
                3.5,
                0,
                zoom,
                {
                  vehicle_id: v.vehicle_id,
                  route_id: v.route_id,
                  color,
                  is_live: isLive,
                  selected: isSelected,
                }
              );
              trainFeatures.push(...carFeatures);
              if (labelPoint) {
                trainFeatures.push({
                  type: 'Feature',
                  properties: {
                    vehicle_id: v.vehicle_id,
                    route_id: v.route_id,
                    train_label: trainLabel,
                    selected: isSelected,
                  },
                  geometry: { type: 'Point', coordinates: labelPoint },
                });
              }
            }
            continue;
          }

          const pos = samplePositionAt(sample, patternMapRef.current, at);
          busFeatures.push({
            type: 'Feature',
            properties: {
              vehicle_id: v.vehicle_id,
              route_id: v.route_id,
              color,
              is_live: isLive,
              selected: isSelected,
              bearing: pos.bearing,
            },
            geometry: { type: 'Point', coordinates: [pos.lon, pos.lat] },
          });
        }

        if (busFeatures.length || hadBuses) busSrc.setData({ type: 'FeatureCollection', features: busFeatures });
        if (trainFeatures.length || hadTrains) trainSrc.setData({ type: 'FeatureCollection', features: trainFeatures });
        hadBuses = busFeatures.length > 0;
        hadTrains = trainFeatures.length > 0;

        if (followPos && nowMs - lastFollowPanMsRef.current >= 380) {
          const center = map.getCenter();
          if (haversineDistanceM(center.lng, center.lat, followPos[0], followPos[1]) > 6) {
            lastFollowPanMsRef.current = nowMs;
            map.easeTo({ center: followPos, duration: 360, easing: (t) => t });
          }
        }
      }
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(rafId);
      instance?.off('style.load', invalidate);
      instance?.off('zoom', invalidate);
      motion.removeEventListener('change', invalidate);
    };
  }, [animatedMapRef, patternMapRef, mapInstanceRef]);

  return (
    <>
      <div ref={containerRef} className="transit-map w-full h-full bg-map-canvas" />
      {isOpenFreeMap(theme) && (
        <footer className="absolute bottom-0 left-0 z-30 bg-surface text-on-surface px-2 text-[10px] sm:text-[11px] leading-5 rounded-tr-md [&_a]:underline">
          <a href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a>
          {' · '}<a href="https://www.openmaptiles.org/" target="_blank" rel="noreferrer">© OpenMapTiles</a>
          {' · '}<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>
        </footer>
      )}
    </>
  );
}

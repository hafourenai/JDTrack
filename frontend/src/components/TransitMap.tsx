'use client';

import {routePaint,overviewTrain} from '@/lib/vehicleArt';
import { installTJ, useTjMotion } from './useTjMotion';
import { telemetry, visibleVehicle } from '@/lib/journey';
import { warningHTML, warningLayers } from '@/lib/bmkgWarnings';
import { cameraIcon, registerCameras } from '@/lib/cameraIcon';

import { freeFlow, railPaint, trafficOpacity, trainLabel } from '@/lib/network';
import { useEffect, useMemo, useRef, useState } from 'react';
import maplibregl, { type GeoJSONSource, type Map as MapLibreMap } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import {
  buildFovConePolygon,
  trainFormation, trainRoofDetails, pointAtDistance, trainWidth, trainRoof, railWake, sampleBus,
  haversineDistanceM,
  advanceVehicle,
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

// Warnings sit below traffic/rail/vehicles and above weather wash in either theme.
export function useWarningLayers(ref: React.MutableRefObject<MapLibreMap | null>, enabled: boolean,
  features: GeoJSON.Feature<GeoJSON.Polygon>[]) {
  useEffect(() => {
    const map = ref.current;
    if (!map || !enabled) return;
    const source = 'jd-bmkg-cap';
    let popup: maplibregl.Popup | undefined;
    const attach = () => {
      if (!map.getLayer('traffic-corridors-line') || map.getSource(source)) return;
      map.addSource(source,{type:'geojson',data:{type:'FeatureCollection',features}});
      for (const layer of warningLayers(document.documentElement.classList.contains('dark')))
        map.addLayer(layer,'traffic-corridors-line');
    };
    const click = (e: maplibregl.MapMouseEvent) => {
      if (!map.getLayer('jd-bmkg-cap-fill')) return;
      // Prefer transit, CCTV, station and weather interactions at overlapping pixels.
      const foreground = ['tj-motion','tj-hit','trains-overview','trains-overview-label','buses-dot','trains-body','trains-coaches','trains-casing','trains-label','stops-rail','cctv-points','cctv-clusters','jd-weather']
        .filter(id=>map.getLayer(id));
      if (foreground.length && map.queryRenderedFeatures(e.point,{layers:foreground}).length) return;
      const hit = map.queryRenderedFeatures(e.point,{layers:['jd-bmkg-cap-fill']})[0];
      if (!hit) return;
      popup?.remove();
      popup = new maplibregl.Popup({className:'hazard-popup',maxWidth:'min(340px, 88vw)'})
        .setLngLat(e.lngLat).setHTML(warningHTML(hit.properties)).addTo(map);
    };
    const style = () => { popup?.remove();attach(); };
    map.on('style.load',style);map.on('click',click);attach();
    return () => {
      popup?.remove();map.off('style.load',style);map.off('click',click);
      if (!ref.current) return;
      for (const id of ['jd-bmkg-cap-line','jd-bmkg-cap-fill']) if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(source)) map.removeSource(source);
    };
  },[ref,enabled,features]);
}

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
  tjMode: string;
  onTjCount: (n:number)=>void;
  selectedRouteId: string | null;
  selectedTrainRouteId: string | null;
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

const isEstimated = (source: VehicleState['source']) => telemetry({ source }).isSimulated;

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
  showEstimated, tjMode, onTjCount,
  selectedRouteId,
  selectedTrainRouteId,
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
  const [tjFocused,setTjFocused]=useState(false);
  const highlightId = selectedRouteId?.startsWith('TJ:') ? null : selectedRouteId ?? selectedTrainRouteId;
  const highlightRef = useRef(highlightId);
  highlightRef.current = highlightId;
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
  selectedRouteIdRef.current = tjFocused ? null : selectedRouteId;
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
      features: patternsRef.current.filter(p =>
        !routeLookupRef.current.get(p.route_id)?.tj || p.route_id === selectedRouteIdRef.current
      ).map((p) => {
        const route = routeLookupRef.current.get(p.route_id);
        const rawColor = route ? routePaint(route) : '#3B82F6';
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

  const buildVisibleStopsGeoJson = (): GeoJSON.FeatureCollection => {
    const visibleStopIds = new Set<string>();
    for (const p of patternsRef.current) {
      const route = routeLookupRef.current.get(p.route_id);
      if (route?.mode_category !== 'rail' && !(route?.tj && p.route_id === selectedRouteIdRef.current)) continue;
      for (const s of p.stops ?? []) {
        visibleStopIds.add(s.stop_id);
      }
    }

    const seenNames = new Set<string>();
    const features: GeoJSON.Feature[] = [];
    for (const stop of stopsRef.current) {
      if (!visibleStopIds.has(stop.stop_id)) continue;
      const key = stop.stop_id.startsWith('TJ:') ? stop.stop_id : stop.name.trim().toLowerCase();
      if (seenNames.has(key)) continue;
      seenNames.add(key);
      features.push({
        type: 'Feature',
        properties: { stop_id: stop.stop_id, name: stop.name, rank: stop.routes.length > 1 ? 0 : 1 },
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
        icon: cameraIcon(c.status, c.stream_state),
        selected: c.camera_id === selectedCameraIdRef.current ? 1 : 0,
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
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, ['case', freeFlow, 0.5, 0.7], 13, ['case', freeFlow, 0.7, 1.5], 16, ['case', freeFlow, 1, 2.6]],
          'line-opacity': trafficOpacity,
        },
      }, firstLabel);
    }

    // 1. Routes (Road lines + rail corridors)
    if (!map.getSource('routes-src')) {
      map.addSource('routes-src', { type: 'geojson', promoteId: 'route_id', data: buildRouteGeoJson() });
      if (highlightRef.current) {
        map.setFeatureState({ source: 'routes-src', id: highlightRef.current }, { highlighted: true });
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
          'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 1, isDark ? 0.22 : 0.17],
        },
      }, firstLabel);

      const { casing, core, ties } = railPaint(isDark);
      const rail = {
        type: 'line' as const, source: 'routes-src',
        filter: ['==', ['get', 'mode_category'], 'rail'] as maplibregl.FilterSpecification,
        layout: { 'line-cap': 'round', 'line-join': 'round' } as const,
      };
      // Only the outer edge carries route color. The neutral bed separates it from the core.
      map.addLayer({ ...rail, id: 'routes-rail-edge', paint: {
        'line-color': ['get', 'color'],
        'line-width': ['interpolate', ['linear'], ['zoom'], 10, 5, 13, 7.5, 16, 10],
        'line-opacity': ['case', ['boolean', ['feature-state', 'highlighted'], false], 0.65, 0],
      } }, firstLabel);
      map.addLayer({ ...rail, id: 'routes-rail-casing', paint: casing }, firstLabel);
      map.addLayer({ ...rail, id: 'routes-rail', paint: core }, firstLabel);
      map.addLayer({ ...rail, id: 'routes-rail-ties', minzoom: 12,
        layout: { 'line-cap': 'butt', 'line-join': 'round' }, paint: ties,
      }, firstLabel);
    }

    // 2. Rail station circles & labels
    if (!map.getSource('stops-rail-src')) {
      map.addSource('stops-rail-src', { type: 'geojson', data: buildVisibleStopsGeoJson() });

      map.addLayer({
        id: 'stops-rail',
        type: 'circle',
        source: 'stops-rail-src',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 1.2, 13, 2, 16, 3],
          'circle-color': isDark ? '#CBD5E1' : '#334155',
          'circle-stroke-color': isDark ? '#0B1120' : '#FFFFFF',
          'circle-stroke-width': 1,
        },
      });

      map.addLayer({
        id: 'stops-rail-label',
        type: 'symbol',
        source: 'stops-rail-src',
        minzoom: 11,
        filter: ['any', ['>=', ['zoom'], 13], ['==', ['get', 'rank'], 0]],
        layout: {
          'text-field': ['get', 'name'],
          'text-font': TEXT_FONT,
          'text-size': ['interpolate', ['linear'], ['zoom'], 11.2, 10, 14, 11.5],
          'text-offset': [0, 0.95],
          'text-anchor': 'top',
          'symbol-sort-key': ['get', 'rank'],
          'text-padding': 5,
          'text-allow-overlap': false,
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
      registerCameras(map, isDark);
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
          'circle-color': isDark ? '#11192C' : '#F8FAFC',
          'circle-stroke-color': isDark ? '#0FB5A6' : '#0F766E',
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
        paint: { 'text-color': isDark ? '#F8FAFC' : '#11192C' },
      });

      map.addLayer({
        id: 'cctv-points',
        type: 'symbol',
        source: 'cctv-src',
        filter: ['!', ['has', 'point_count']],
        layout: {
          visibility: cctvVis,
          'icon-image': ['get', 'icon'],
          'icon-size': ['case', ['==', ['get', 'selected'], 1], 1.25, 1],
          'icon-allow-overlap': true,
          'icon-ignore-placement': true,
          'symbol-sort-key': ['get', 'selected'],
        },
      });
    }

    // Both wakes share the corresponding vehicle upload, below all markers.
    installTJ(map);
    if (!map.getSource('vehicles-src')) {
      for (const source of ['vehicles-src', 'trains-src']) {
        const rail = source === 'trains-src';
        map.addSource(source, {
          type: 'geojson', tolerance: 0, data: { type: 'FeatureCollection', features: [] },
        });
        map.addLayer({
          id: rail ? 'trains-wake' : 'buses-wake', type: 'line', source,
          minzoom: rail ? 0 : 11.5, filter: ['has', 'fade'],
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: {
            'line-color': ['get', 'color'],
            'line-width': ['*', rail ? 2.8 : 2, ['get', 'fade']],
            'line-opacity': ['*', rail ? 0.42 : 0.29, ['get', 'fade']],
          },
        });
      }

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

      map.addLayer({
        id: 'buses-dot',
        filter: ['has', 'vehicle_id'],
        type: 'circle',
        source: 'vehicles-src',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 2.5, 12, 3.25, 14, 4, 16, 5.5],
          'circle-color': ['get', 'color'],
          'circle-opacity': ['case', ['==', ['get', 'is_live'], 1], 1, 0.88],
          'circle-stroke-color': isDark ? '#11192C' : '#FFFFFF',
          'circle-stroke-width': 0.85,
        },
      });
      map.addLayer({
        id: 'trains-selected-halo',
        type: 'line',
        source: 'trains-src',
        filter: ['all', ['==', ['geometry-type'], 'LineString'], ['==', ['get', 'selected'], 1], ['!=', ['get', 'formation_part'], 'coach']],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-opacity': 0.18,
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, trainWidth(13), 13, trainWidth(17), 16, trainWidth(24), 19, trainWidth(48)],
        },
      });

      map.addLayer({
        id: 'trains-casing',
        type: 'line',
        source: 'trains-src',
        filter: ['all', ['has', 'vehicle_id'], ['!=', ['get', 'formation_part'], 'coach']],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': isDark ? '#101827' : '#FFFFFF',
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, trainWidth(7.8), 13, trainWidth(10.8), 16, trainWidth(14.8), 19, trainWidth(30)],
          'line-opacity': 0.95,
        },
      });

      map.addLayer({
        id: 'trains-body',
        type: 'line',
        source: 'trains-src',
        filter: ['==', ['get', 'formation_part'], 'silhouette'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-opacity': ['case', ['==', ['get', 'is_live'], 1], 1, 0.94],
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, trainWidth(5.6), 13, trainWidth(8.4), 16, trainWidth(12), 19, trainWidth(26)],
        },
      });
      map.addLayer({
        id: 'trains-coaches',
        type: 'line',
        source: 'trains-src',
        filter: ['==', ['get', 'formation_part'], 'coach'],
        layout: { 'line-cap': 'butt', 'line-join': 'round' },
        paint: {
          'line-color': ['get', 'color'],
          'line-opacity': ['case', ['==', ['get', 'is_live'], 1], 1, 0.94],
          'line-width': ['interpolate', ['linear'], ['zoom'], 13.5, trainWidth(9), 16, trainWidth(12), 19, trainWidth(26)],
        },
      });
      // The silver roof overlays the route-colored side band; the dark front
      // glazing and roof equipment are separate, track-aligned details.
      map.addLayer({
        id: 'trains-roof', type: 'line', source: 'trains-src',
        filter: ['==', ['get', 'formation_part'], 'silhouette'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': trainRoof,
          'line-width': ['interpolate', ['linear'], ['zoom'], 10.5, trainWidth(3.8), 13, trainWidth(5.5), 16, trainWidth(8.2), 19, trainWidth(18)],
        },
      });
      map.addLayer({
        id: 'trains-coach-roof', type: 'line', source: 'trains-src',
        filter: ['==', ['get', 'formation_part'], 'coach'],
        layout: { 'line-cap': 'butt', 'line-join': 'round' },
        paint: {
          'line-color': trainRoof,
          'line-width': ['interpolate', ['linear'], ['zoom'], 13.5, trainWidth(6), 16, trainWidth(8.2), 19, trainWidth(18)],
        },
      });
      for (const side of [-1, 1]) {
        map.addLayer({
          id: `trains-side-windows-${side}`, type: 'line', source: 'trains-src', minzoom: 17,
          filter: ['in', ['get', 'formation_part'], ['literal', ['silhouette', 'coach']]],
          layout: { 'line-cap': 'butt', 'line-join': 'round' },
          paint: {
            'line-color': '#354255',
            'line-opacity': 0.86,
            'line-width': ['interpolate', ['linear'], ['zoom'], 17, trainWidth(1.6), 19, trainWidth(2.8)],
            'line-offset': ['interpolate', ['linear'], ['zoom'], 17, trainWidth(side * 5.4), 19, trainWidth(side * 10.5)],
            'line-dasharray': [2.5, 2],
          },
        });
      }
      map.addLayer({
        id: 'trains-vent', type: 'line', source: 'trains-src', minzoom: 13.2,
        filter: ['==', ['get', 'roof_detail'], 'vent'],
        layout: { 'line-cap': 'butt', 'line-join': 'round' },
        paint: {
          'line-color': '#657d94',
          'line-width': ['interpolate', ['linear'], ['zoom'], 13.2, trainWidth(2.7), 16, trainWidth(4.7), 19, trainWidth(11)],
        },
      });
      // Narrow panel seams are roof texture, independent of verified coach count.
      map.addLayer({
        id:'trains-panels',type:'line',source:'trains-src',minzoom:13.5,
        filter:['==',['get','formation_part'],'silhouette'],
        paint:{'line-color':'#596e85','line-opacity':.58,
          'line-width':['interpolate',['linear'],['zoom'],13.5,6,16,9,19,19],
          'line-dasharray':[.12,2.3]}
      });
      map.addLayer({
        id:'trains-vent-fins',type:'line',source:'trains-src',minzoom:16,
        filter:['==',['get','roof_detail'],'vent'],
        paint:{'line-color':'#edf4fa','line-dasharray':[.22,.29],
          'line-width':['interpolate',['linear'],['zoom'],16,2.6,19,7]}
      });
      map.addLayer({
        id:'trains-cab',type:'line',source:'trains-src',
        filter:['==',['get','roof_detail'],'windscreen'],
        layout:{'line-cap':'round'},
        paint:{
          'line-color':['match',['get','train_style'],'airport','#12649d','mrt','#154985',
            'lrt','#ef722f','lrtj','#c72f52','#d92d40'],
          'line-width':['interpolate',['linear'],['zoom'],11.5,trainWidth(6),13,trainWidth(8.4),
            16,trainWidth(12),19,trainWidth(25)]
        }
      });
      map.addLayer({
        id: 'trains-windscreen', type: 'line', source: 'trains-src',
        filter: ['==', ['get', 'roof_detail'], 'windscreen'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': '#172e46',
          'line-width': ['interpolate', ['linear'], ['zoom'], 11.5, trainWidth(3.1), 13, trainWidth(4.1), 16, trainWidth(6.5), 19, trainWidth(16)],
        },
      });
      map.addLayer({
        id: 'trains-headlight', type: 'line', source: 'trains-src', minzoom: 17,
        filter: ['==', ['get', 'roof_detail'], 'headlight'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#FFF1B8', 'line-width': ['interpolate', ['linear'], ['zoom'], 17, 2.4, 19, 4.5] },
      });
      map.addLayer({
        id:'trains-overview',type:'symbol',source:'trains-src',filter:['has','pictogram'],
        layout:{
          'icon-image':['get','pictogram'],'icon-rotate':['get','heading'],
          'icon-rotation-alignment':'map','icon-pitch-alignment':'viewport',
          'icon-size':['interpolate',['linear'],['zoom'],9,.69,11,.82,14.5,1.06],
          'icon-allow-overlap':true,'icon-ignore-placement':true,'symbol-sort-key':['get','selected']
        }
      });
      map.addLayer({
        id:'trains-overview-label',type:'symbol',source:'trains-src',minzoom:11.2,
        filter:['has','pictogram'],
        layout:{
          'text-field':['get','train_label'],'text-font':TEXT_FONT,'text-size':11.5,
          'text-variable-anchor':['right','left','top','bottom'],'text-radial-offset':2.3,
          'text-padding':5
        },
        paint:{'text-color':'#132e4a','text-halo-color':'#ffffff','text-halo-width':2}
      });
      map.addLayer({
        id: 'trains-label', type: 'symbol', source: 'trains-src', minzoom: 11.2,
        filter: ['all',['has','train_label'],['!', ['has','pictogram']]],
        layout: {
          'symbol-placement': 'line-center', 'text-rotation-alignment': 'viewport',
          'text-field': ['get', 'train_label'], 'text-font': TEXT_FONT,
          'text-size': 11.5, 'text-anchor': 'bottom-left', 'text-offset': [1.6, -1.3],
          'text-allow-overlap': false, 'text-ignore-placement': false, 'text-padding': 4,
        },
        paint: {
          'text-color': '#132e4a',
          'text-halo-color': '#FFFFFF', 'text-halo-width': 2,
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

    const interactiveVehicleLayers = ['trains-overview','trains-overview-label','buses-dot', 'trains-body', 'trains-coaches', 'trains-casing', 'trains-label'];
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
      customAttribution: '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a> · <a href="https://ppid.transjakarta.co.id/informasi/berkala">GTFS © PT Transportasi Jakarta</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>',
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
    (map?.getSource('stops-rail-src') as GeoJSONSource | undefined)?.setData(buildVisibleStopsGeoJson());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [patterns, routes, stops, selectedRouteId,tjFocused]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;
    if (!highlightId) return;
    const target = { source: 'routes-src', id: highlightId };
    if (map.getSource(target.source)) map.setFeatureState(target, { highlighted: true });
    return () => {
      if (mapInstanceRef.current && map.getSource(target.source)) map.removeFeatureState(target, 'highlighted');
    };
  }, [highlightId, mapInstanceRef]);

  useEffect(() => {
    const map = mapInstanceRef.current;
    (map?.getSource('cctv-src') as GeoJSONSource | undefined)?.setData(buildCameraGeoJson());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameras, selectedCameraId]);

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
    const pos = entry;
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
  }, [showCctv, showTraffic, showEstimated, mapInstanceRef]);

  useTjMotion(mapInstanceRef,routes,patterns,stops,selectedRouteId,tjMode,showEstimated,onTjCount,setTjFocused);
  const dirty = useRef(true);
  useEffect(() => {
    dirty.current = true;
  }, [routes, patterns, selectedVehicleId, selectedRouteId, showEstimated, followVehicleId, vehicleRevision]);

  // Sample on display frames. Each worker drains only its own latest visible changes.
  useEffect(() => {
    let rafId = 0;
    const busFeatures: GeoJSON.Feature[] = [];
    const trainFeatures: GeoJSON.Feature[] = [];
    function wake(out: GeoJSON.Feature[], color: string, coordinates: number[][], fade: number) {
      if (coordinates.length >= 2) out.push({
        type: 'Feature', properties: { color, fade }, geometry: { type: 'LineString', coordinates },
      });
    }
    let busPending = false;
    let trainPending = false;
    let visible = true;
    let moving = false;
    let busCount = 0;
    let trainCount = 0;
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const invalidate = () => { dirty.current = true; };
    const instance = mapInstanceRef.current;
    instance?.on('style.load', invalidate);
    instance?.on('move', invalidate);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      invalidate();
    });
    if (instance) observer.observe(instance.getContainer());
    motion.addEventListener('change', invalidate);

    const tick = (nowMs: number) => {
      rafId = window.requestAnimationFrame(tick);
      if (document.hidden || !visible || (!dirty.current && !moving && !busPending && !trainPending)) return;
      const map = mapInstanceRef.current;
      const busSrc = map?.getSource('vehicles-src') as GeoJSONSource | undefined;
      const trainSrc = map?.getSource('trains-src') as GeoJSONSource | undefined;

      if (map && busSrc && trainSrc) {
        const refresh = dirty.current;
        const bounds = map.getBounds();
        dirty.current = false;
        moving = false;
        const zoom = map.getZoom();
        const showEst = showEstimatedRef.current;
        const selRoute = selectedRouteIdRef.current;
        const selVehicle = selectedVehicleIdRef.current;

        busFeatures.length = trainFeatures.length = 0;
        const followId = followVehicleIdRef.current;
        let followPos: [number, number] | null = null;

        for (const entry of animatedMapRef.current.values()) {
          const v = entry.state;
          const est = isEstimated(v.source);
          if (!visibleVehicle(v, showEst)) continue;
          if (selRoute && v.route_id !== selRoute) continue;

          const pts = patternMapRef.current.get(v.pattern_id);
          const active = advanceVehicle(entry, pts, nowMs, motion.matches);
          const center: [number, number] = [entry.lon, entry.lat];
          if (v.vehicle_id === followId) followPos = center;
          if (!bounds.contains(center) && v.vehicle_id !== followId) continue;
          moving ||= active;

          const route = routeLookupRef.current.get(v.route_id);
          const color = route?.color ?? '#DC2626';
          const modeCategory = v.mode_category ?? route?.mode_category ?? 'mixed';
          const isSelected = v.vehicle_id === selVehicle ? 1 : 0;
          const isLive = est ? 0 : 1;

          const trail = active && v.speed_mps > 0.05 && v.status !== 'STOPPED_AT' && nowMs - entry.receivedAtMs < 12_000;
          const properties = {
            vehicle_id: v.vehicle_id, route_id: v.route_id, color, is_live: isLive, selected: isSelected,
          };
          if (modeCategory === 'rail') {
            if (!pts || pts.length < 2 || entry.distance === null) continue;
            const formation = trainFormation(entry.distance, pts, v, zoom);
            if(zoom<14.5) {
              const pictogram='rail-'+formation.style+'-'+color+'-'+isSelected;
              if(!map.hasImage(pictogram)) {
                map.addImage(pictogram,overviewTrain(color,formation.style,Boolean(isSelected)),{pixelRatio:3});
              }
              const heading=pointAtDistance(pts,entry.distance).bearing;
              trainFeatures.push({type:'Feature',geometry:{type:'Point',coordinates:center},
                properties:{...properties,pictogram,heading,train_style:formation.style,
                  train_label:trainLabel(telemetry(v).trainNumber,route?.short_name)}});
              trainPending ||= active;
              continue;
            }
            const { rear, coordinates, cars } = formation;
            if (trail) {
              const step = Math.min(80, 5 * 77_800 / 2 ** zoom);
              railWake(rear, pts, step).forEach((part, i) => wake(trainFeatures, color, part, 1 - i * 0.35));
            }
            if (coordinates.length < 2) continue;
            trainFeatures.push({
              type: 'Feature', geometry: { type: 'LineString', coordinates },
              properties: {
                ...properties, train_number: telemetry(v).trainNumber,
                route_short_name: route?.short_name, headsign: v.headsign,
                train_label: trainLabel(telemetry(v).trainNumber, route?.short_name),
                formation_part: cars.length ? 'outline' : 'silhouette', train_style: formation.style,
              },
            });
            for (const car of cars) {
              trainFeatures.push({
                type: 'Feature',
                geometry: { type: 'LineString', coordinates: car },
                properties: { ...properties, formation_part: 'coach', train_style: formation.style },
              });
            }
            const details=trainRoofDetails(pts,formation,zoom);
            for (const detail of details) {
              trainFeatures.push({
                type: 'Feature',
                geometry: { type: 'LineString', coordinates: detail.coordinates },
                properties: { roof_detail: detail.kind, train_style: formation.style },
              });
            }
            trainPending ||= active;
          } else {
            if (trail && zoom >= 11.5) {
              const history = entry.history ??= [];
              if (nowMs - (entry.sampledAt ?? -Infinity) >= 350) {
                sampleBus(history, center);
                entry.sampledAt = nowMs;
              }
              let next = center;
              for (let i = history.length - 1; i >= 0; i--) {
                if (history[i] !== next) wake(busFeatures, color, [history[i], next], 1 - (history.length - 1 - i) * 0.16);
                next = history[i];
              }
            } else entry.history = undefined;
            busFeatures.push({
              type: 'Feature', properties: { ...properties, bearing: entry.bearing },
              geometry: { type: 'Point', coordinates: center },
            });
            busPending ||= active;
          }
        }

        busPending ||= (refresh && busFeatures.length > 0) || busCount !== busFeatures.length;
        trainPending ||= (refresh && trainFeatures.length > 0) || trainCount !== trainFeatures.length;
        if (busPending && busSrc.loaded()) {
          busSrc.setData({ type: 'FeatureCollection', features: busFeatures.slice() });
          busCount = busFeatures.length;
          busPending = false;
        }
        if (trainPending && trainSrc.loaded()) {
          trainSrc.setData({ type: 'FeatureCollection', features: trainFeatures.slice() });
          trainCount = trainFeatures.length;
          trainPending = false;
        }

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
      instance?.off('move', invalidate);
      observer.disconnect();
      motion.removeEventListener('change', invalidate);
    };
  }, [animatedMapRef, patternMapRef, mapInstanceRef]);

  return (
    <>
      <div ref={containerRef} className="transit-map w-full h-full bg-map-canvas" />
      {showEstimated && patterns.some(p=>p.tj_offsets) && <aside className="tj-notice">TJ · Posisi, waktu tiba dan ID model berdasarkan interval resmi, bukan GPS</aside>}
      {isOpenFreeMap(theme) && (
        <footer className="absolute bottom-0 left-0 z-30 bg-surface text-on-surface px-2 text-[10px] sm:text-[11px] leading-5 rounded-tr-md [&_a]:underline">
          <a href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a>
          {' · '}<a href="https://www.openmaptiles.org/" target="_blank" rel="noreferrer">© OpenMapTiles</a>
          {' · '}<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a> · <a href="https://ppid.transjakarta.co.id/informasi/berkala">GTFS © PT Transportasi Jakarta</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
        </footer>
      )}
    </>
  );
}

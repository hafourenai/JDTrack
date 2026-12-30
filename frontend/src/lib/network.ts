import type { ExpressionSpecification } from 'maplibre-gl';

export function trainLabel(number?: string | null, shortName?: string) {
  return number?.trim() || shortName?.trim() || '';
}

export const freeFlow: ExpressionSpecification = ['>=', ['get', 'congestion_ratio'], 0.75];
export const trafficOpacity: ExpressionSpecification = [
  'step', ['zoom'], ['case', freeFlow, 0, 0.36],
  12, ['case', freeFlow, 0.09, 0.43],
  15, ['case', freeFlow, 0.13, 0.54],
];

export function railPaint(dark: boolean) {
  const bed = dark ? '#0B1120' : '#FFFFFF';
  const width = (far: number, mid: number, near: number): ExpressionSpecification =>
    ['interpolate', ['linear'], ['zoom'], 10, far, 13, mid, 16, near];
  return {
    casing: { 'line-color': bed, 'line-width': width(3, 5, 7), 'line-opacity': 0.95 },
    core: { 'line-color': dark ? '#94A3B8' : '#334155', 'line-width': width(1.4, 3, 4.6), 'line-opacity': 0.88 },
    ties: {
      'line-color': bed, 'line-width': width(0.6, 1.25, 2.2), 'line-dasharray': [3, 3],
      'line-opacity': ['interpolate', ['linear'], ['zoom'], 12, 0, 13, 0.78, 16, 0.9] as ExpressionSpecification,
    },
  };
}

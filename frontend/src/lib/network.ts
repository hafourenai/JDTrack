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

export function railOpacity(selected: string | null): ExpressionSpecification {
  return ['case', ['boolean', ['feature-state', 'highlighted'], false], 1, selected ? 0.28 : 0.85];
}

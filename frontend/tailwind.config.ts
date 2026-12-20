import type { Config } from 'tailwindcss';

const rgbVar = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: 'class',
  content: ['./src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        'map-canvas': rgbVar('map-canvas'),
        surface: rgbVar('surface'),
        'on-surface': rgbVar('on-surface'),
        'surface-container': rgbVar('surface-container'),
        'on-surface-variant': rgbVar('on-surface-variant'),
        outline: rgbVar('outline'),
        'outline-variant': rgbVar('outline-variant'),
        primary: rgbVar('primary'),
        'on-primary': rgbVar('on-primary'),
        'primary-container': rgbVar('primary-container'),
        'on-primary-container': rgbVar('on-primary-container'),
        crowd: rgbVar('crowd'),
        secondary: rgbVar('secondary'),
        'secondary-container': rgbVar('secondary-container'),
        'on-secondary-container': rgbVar('on-secondary-container'),
        warning: rgbVar('warning'),
        'warning-container': rgbVar('warning-container'),
        'on-warning-container': rgbVar('on-warning-container'),
        error: rgbVar('error'),
      },
      fontFamily: {
        headline: ['var(--font-plus-jakarta)', 'sans-serif'],
        body: ['var(--font-inter)', 'sans-serif'],
        mono: ['var(--font-jetbrains-mono)', 'monospace'],
      },
    },
  },
  plugins: [],
};

export default config;

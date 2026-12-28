'use client';

import { useEffect, useState } from 'react';
import type { ThemePreference } from '@/types/transit';

const STORAGE_KEY = 'jdtrack-theme-pref';

function getJakartaClock(nowMs: number): { hour: number; clockLabel: string } {
  const parts = new Intl.DateTimeFormat('id-ID', {
    timeZone: 'Asia/Jakarta',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(new Date(nowMs));

  const hourStr = parts.find((p) => p.type === 'hour')?.value ?? '12';
  const minStr = parts.find((p) => p.type === 'minute')?.value ?? '00';
  return { hour: Number(hourStr) % 24, clockLabel: `${hourStr}:${minStr} WIB` };
}

export function useTimeTheme(serverTimeIso?: string) {
  const [preference, setPreference] = useState<ThemePreference>('auto');
  // Selisih server - klien (ms) agar jam mengikuti server_time dari /api/meta
  const [offsetMs, setOffsetMs] = useState(0);
  const [nowMs, setNowMs] = useState(0);
  const [isMounted, setIsMounted] = useState(false);

  useEffect(() => {
    setIsMounted(true);
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === 'auto' || saved === 'light' || saved === 'dark') setPreference(saved);
  }, []);

  useEffect(() => {
    if (!serverTimeIso) return;
    const t = new Date(serverTimeIso).getTime();
    if (!Number.isNaN(t)) setOffsetMs(t - Date.now());
  }, [serverTimeIso]);

  useEffect(() => {
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const clock = getJakartaClock(nowMs ? nowMs + offsetMs : 0);
  const isDaytime = isMounted && clock.hour >= 6 && clock.hour < 18;
  const resolvedTheme: 'light' | 'dark' =
    preference === 'auto' ? (isDaytime ? 'light' : 'dark') : preference;

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('dark', resolvedTheme === 'dark');
    root.style.colorScheme = resolvedTheme;
  }, [resolvedTheme]);

  const chooseTheme = (next: ThemePreference) => {
    setPreference(next);
    window.localStorage.setItem(STORAGE_KEY, next);
  };

  const cyclePreference = () => {
    chooseTheme(preference === 'auto' ? 'light' : preference === 'light' ? 'dark' : 'auto');
  };

  return {
    themeReady: isMounted,
    preference,
    resolvedTheme,
    isDaytime,
    clockLabel: clock.clockLabel,
    chooseTheme,
    cyclePreference,
  };
}

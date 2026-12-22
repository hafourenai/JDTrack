'use client';

import { useEffect, useRef, useState } from 'react';
import Hls from 'hls.js';
import { ExternalLink, RefreshCw, Video, WifiOff, X } from 'lucide-react';
import type { CctvCamera } from '@/types/transit';
import { API_BASE } from '@/lib/env';

function resolveStreamUrl(url?: string | null): string | null {
  if (!url) return null;
  return url.startsWith('/') ? `${API_BASE}${url}` : url;
}

interface CctvPlayerCardProps {
  camera: CctvCamera;
  onClose: () => void;
}

const CAMERA_STATUS_META: Record<
  CctvCamera['status'],
  { label: string; dotClass: string; badgeClass: string }
> = {
  standby: {
    label: 'Standby',
    dotClass: 'bg-sky-600 dark:bg-sky-400',
    badgeClass:
      'bg-sky-100 border-sky-300 text-sky-900 dark:bg-sky-950/80 dark:border-sky-500/50 dark:text-sky-200',
  },
  online: {
    label: 'Online',
    dotClass: 'bg-primary',
    badgeClass: 'bg-primary-container/75 border-primary/40 text-on-primary-container',
  },
  degraded: {
    label: 'Degraded',
    dotClass: 'bg-warning',
    badgeClass: 'bg-warning-container/75 border-warning/50 text-on-warning-container',
  },
  offline: {
    label: 'Offline',
    dotClass: 'bg-error',
    badgeClass: 'bg-surface-container border-error/50 text-error',
  },
};

function appendCacheBuster(url: string, key: number): string {
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}t=${key}`;
}

function formatCheckedAtWib(iso?: string | null): string {
  if (!iso) return 'Status belum diverifikasi';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return 'Status belum diverifikasi';
  const parts = new Intl.DateTimeFormat('id-ID', {
    timeZone: 'Asia/Jakarta',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(dt);
  const hh = parts.find((p) => p.type === 'hour')?.value ?? '00';
  const mm = parts.find((p) => p.type === 'minute')?.value ?? '00';
  return `Dicek ${hh}:${mm} WIB`;
}

export function CctvPlayerCard({ camera, onClose }: CctvPlayerCardProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [status, setStatus] = useState<'loading' | 'playing' | 'snapshot' | 'offline' | 'standby' | 'embed' | 'error'>('loading');
  const [reloadKey, setReloadKey] = useState(0);
  const [forceRetryOffline, setForceRetryOffline] = useState(false);

  const normalizedStreamUrl = resolveStreamUrl(camera.stream_url) ?? '';
  const normalizedSnapshotUrl = resolveStreamUrl(camera.snapshot_url);
  const isEmbed = camera.delivery_mode === 'embed';
  const isDirect = camera.delivery_mode === 'direct';

  useEffect(() => {
    setForceRetryOffline(false);
  }, [camera.camera_id]);

  // Initialize HLS, snapshot, embed, or offline state strictly on-demand while card is mounted
  useEffect(() => {
    if (isEmbed) {
      setStatus('embed');
      return;
    }
    if (camera.status === 'standby' && !forceRetryOffline) {
      setStatus('standby');
      return;
    }
    if (camera.status === 'offline' && !forceRetryOffline) {
      setStatus('offline');
      return;
    }
    if (camera.stream_type === 'snapshot') {
      setStatus('snapshot');
      return;
    }

    const video = videoRef.current;
    if (!video) return;

    let hls: Hls | null = null;
    let visibilityCleanup = () => {};
    setStatus('loading');

    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = normalizedStreamUrl;
      video
        .play()
        .then(() => setStatus('playing'))
        .catch(() => setStatus(normalizedSnapshotUrl ? 'snapshot' : 'error'));
    } else if (Hls.isSupported()) {
      hls = new Hls({ lowLatencyMode: true, maxBufferLength: 6 });
      hls.loadSource(normalizedStreamUrl);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        video
          .play()
          .then(() => setStatus('playing'))
          .catch(() => setStatus(normalizedSnapshotUrl ? 'snapshot' : 'error'));
      });
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) setStatus(normalizedSnapshotUrl ? 'snapshot' : 'error');
      });
      const onVisibilityChange = () => {
        if (document.hidden) {
          hls?.stopLoad();
          video.pause();
        } else {
          hls?.startLoad();
          void video.play().catch(() => setStatus(normalizedSnapshotUrl ? 'snapshot' : 'error'));
        }
      };
      document.addEventListener('visibilitychange', onVisibilityChange);
      visibilityCleanup = () => document.removeEventListener('visibilitychange', onVisibilityChange);
    } else {
      setStatus(normalizedSnapshotUrl ? 'snapshot' : 'error');
    }

    // Cleanup wajib: hentikan stream segera saat kartu ditutup atau kamera diganti
    return () => {
      visibilityCleanup();
      if (hls) {
        hls.stopLoad();
        hls.destroy();
      }
      video.pause();
      video.removeAttribute('src');
      video.load();
    };
  }, [
    camera.camera_id,
    camera.status,
    camera.stream_state,
    camera.stream_type,
    normalizedStreamUrl,
    normalizedSnapshotUrl,
    isEmbed,
    forceRetryOffline,
    reloadKey,
  ]);

  // Auto-refresh snapshot every ~8s (respecting poll_ttl_sec) ONLY when card is open and tab is visible
  useEffect(() => {
    if (status !== 'snapshot') return;
    const refreshMs = Math.max(3, camera.poll_ttl_sec ?? 8) * 1000;

    const timer = window.setInterval(() => {
      if (!document.hidden) {
        setReloadKey((k) => k + 1);
      }
    }, refreshMs);

    const onVisibilityChange = () => {
      if (!document.hidden) {
        setReloadKey((k) => k + 1);
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [status, camera.camera_id, camera.poll_ttl_sec]);

  const snapshotBase = normalizedSnapshotUrl ?? (normalizedStreamUrl || null);
  const camHealth = CAMERA_STATUS_META[camera.status] ?? CAMERA_STATUS_META.online;
  const checkedLabel = formatCheckedAtWib(camera.checked_at);
  const deliveryBadge = isEmbed ? 'Embed' : isDirect ? 'Direct' : 'Proxy';

  return (
    <article
      aria-label={`Pemutar CCTV ${camera.name}`}
      className="w-full sm:w-80 rounded-2xl bg-surface/92 backdrop-blur-md border border-outline shadow-lg p-4 flex flex-col gap-3"
    >
      <header className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="inline-flex items-center justify-center w-8 h-8 rounded-lg bg-secondary-container text-on-secondary-container shrink-0">
            <Video className="w-4 h-4" />
          </span>
          <div className="min-w-0">
            <h2 className="font-headline text-sm font-semibold text-on-surface truncate">
              {camera.name}
            </h2>
            <p className="font-mono text-xs text-on-surface-variant truncate">
              {camera.operator} · {camera.corridor}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            aria-label="Muat ulang stream"
            onClick={() => setReloadKey((k) => k + 1)}
            className="w-8 h-8 rounded-md bg-surface-container/70 border border-outline flex items-center justify-center text-on-surface-variant hover:text-on-surface"
          >
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            aria-label="Tutup CCTV"
            onClick={onClose}
            className="w-8 h-8 rounded-md bg-surface-container/70 border border-outline flex items-center justify-center text-on-surface-variant hover:text-on-surface"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </header>

      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <span
            className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border font-mono text-[11px] font-medium ${camHealth.badgeClass}`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${camHealth.dotClass}`} />
            {camHealth.label}
          </span>
          <span className="px-2 py-0.5 rounded-full border border-outline bg-surface-container font-mono text-[11px] text-on-surface-variant">
            {deliveryBadge}
          </span>
        </div>
        <span className="font-mono text-[11px] text-on-surface-variant tabular-nums">
          {checkedLabel}
        </span>
      </div>

      <div className="relative aspect-video w-full rounded-xl overflow-hidden bg-black border border-outline">
        {status === 'standby' ? (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2 bg-slate-900/95 text-slate-100 p-4 text-center">
            <Video className="w-6 h-6 text-sky-300 shrink-0" />
            <p className="text-xs font-semibold text-slate-100">Standby (Stream Tidur)</p>
            <p className="text-[11px] leading-relaxed text-slate-300">
              Kamera aktif di jaringan Dishub Depok tetapi stream HLS sedang standby. Tidak memutar otomatis agar hemat kuota.
            </p>
            <button
              type="button"
              onClick={() => {
                setForceRetryOffline(true);
                setStatus('loading');
                setReloadKey((k) => k + 1);
              }}
              className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-semibold hover:opacity-90"
            >
              Coba Muat Stream
            </button>
          </div>
        ) : status === 'error' ? (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2 bg-slate-950/95 text-slate-100 p-4 text-center">
            <WifiOff className="w-6 h-6 text-amber-400 shrink-0" />
            <p className="text-xs font-semibold text-slate-100">
              {camera.status === 'standby' || camera.stream_state === 'standby'
                ? 'Stream Masih Standby'
                : 'Stream Tidak Tersedia'}
            </p>
            <p className="text-[11px] leading-relaxed text-slate-300">
              {camera.status === 'standby' || camera.stream_state === 'standby'
                ? 'Server Dishub Depok melaporkan stream belum dibangunkan (exists=0).'
                : 'Gagal memuat stream video dari kamera ini.'}
            </p>
            <button
              type="button"
              onClick={() => {
                setForceRetryOffline(true);
                setStatus('loading');
                setReloadKey((k) => k + 1);
              }}
              className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-semibold hover:opacity-90"
            >
              Coba Lagi
            </button>
          </div>
        ) : status === 'offline' ? (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2 bg-surface-container/90 text-on-surface p-4 text-center">
            <WifiOff className="w-6 h-6 text-error" />
            <p className="text-xs font-medium">Kamera sedang offline atau tidak merespons.</p>
            <button
              type="button"
              onClick={() => {
                setForceRetryOffline(true);
                setReloadKey((k) => k + 1);
              }}
              className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-semibold hover:opacity-90"
            >
              Coba Lagi
            </button>
          </div>
        ) : status === 'embed' ? (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2.5 bg-surface-container/90 text-on-surface p-4 text-center">
            <Video className="w-6 h-6 text-secondary" />
            <p className="text-xs text-on-surface-variant">
              Stream ini hanya tersedia melalui portal resmi penyedia.
            </p>
            {normalizedStreamUrl && (
              <a
                href={normalizedStreamUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-secondary text-white text-xs font-semibold hover:opacity-90"
              >
                <span>Buka Portal Resmi</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            )}
          </div>
        ) : status === 'snapshot' && snapshotBase ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={appendCacheBuster(snapshotBase, reloadKey)}
            alt={camera.name}
            className="w-full h-full object-cover"
          />
        ) : (
          <video ref={videoRef} muted playsInline controls className="w-full h-full object-cover" />
        )}

        {(status === 'playing' || status === 'snapshot' || status === 'loading') && (
          <div className="absolute top-2 left-2 flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-black/70 text-white font-mono text-[11px]">
            <span
              className={`w-2 h-2 rounded-full ${
                status === 'playing'
                  ? 'bg-red-500 animate-pulse'
                  : status === 'snapshot'
                  ? 'bg-secondary'
                  : 'bg-warning'
              }`}
            />
            {status === 'playing'
              ? 'LIVE HLS'
              : status === 'snapshot'
              ? 'SNAPSHOT'
              : 'MEMUAT...'}
          </div>
        )}
      </div>

      <p className="text-[11px] text-on-surface-variant">
        {status === 'standby'
          ? 'Stream standby tidak diputar otomatis; klik Coba Muat Stream jika baru dibangunkan.'
          : status === 'offline'
          ? 'Stream tidak dimuat otomatis saat kamera offline untuk menghemat kuota.'
          : status === 'error'
          ? 'Stream gagal dimuat atau belum aktif di server penyedia.'
          : status === 'embed'
          ? 'Tautan eksternal dibuka langsung di tab baru sesuai ketentuan penyedia.'
          : status === 'snapshot'
          ? `Refresh otomatis tiap ${Math.max(3, camera.poll_ttl_sec ?? 8)} dtk saat kartu terbuka & tab aktif.`
          : 'Stream on-demand aktif hanya saat kartu terbuka dan otomatis terputus saat ditutup.'}
      </p>
    </article>
  );
}

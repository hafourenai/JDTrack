'use client';

import { useEffect, useRef, useState } from 'react';
import { parseVoice, type Command } from '@/lib/voice';

type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start(): void;
  abort(): void;
  onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: (e: { error: string }) => void;
  onend: () => void;
};
type Constructor = new () => Recognition;

function nativeRecognition() {
  const browser = window as Window & { SpeechRecognition?: Constructor; webkitSpeechRecognition?: Constructor };
  return browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
}

export function useVoiceCommands(execute: (command: Command) => string) {
  const [supported, setSupported] = useState(false);
  const [denied, setDenied] = useState(false);
  const [listening, setListening] = useState(false);
  const [feedback, setFeedback] = useState('');
  const current = useRef<Recognition | null>(null);
  const timeout = useRef<number>();
  const clear = useRef<number>();

  function cancel() {
    const active = current.current;
    current.current = null;
    window.clearTimeout(timeout.current);
    window.clearTimeout(clear.current);
    active?.abort();
  }

  useEffect(() => {
    setSupported(Boolean(nativeRecognition()));
    return cancel;
  }, []);

  function stop() {
    cancel();
    setListening(false);
    setFeedback('');
  }

  function listen(lang: string) {
    const Native = nativeRecognition();
    if (!Native || denied) return;
    if (current.current) return stop();
    window.clearTimeout(clear.current);
    setFeedback('');
    try {
      const recognition = new Native();
      current.current = recognition;
      recognition.lang = lang;
      recognition.continuous = false;
      recognition.interimResults = false;
      const finish = (message: string) => {
        stop();
        setFeedback(message);
        clear.current = window.setTimeout(() => setFeedback(''), 6000);
      };
      recognition.onresult = event => {
        if (current.current !== recognition) return;
        const text = event.results[0]?.[0]?.transcript?.trim() || '';
        const action = parseVoice(text);
        finish('“' + text.slice(0, 90) + '” · ' + (action ? execute(action) : 'Perintah tidak dikenali'));
      };
      recognition.onerror = event => {
        if (current.current !== recognition) return;
        if (['not-allowed', 'service-not-allowed'].includes(event.error)) setDenied(true);
        finish('Pengenalan suara tidak tersedia');
      };
      recognition.onend = () => {
        if (current.current === recognition) finish('Tidak ada perintah');
      };
      setListening(true);
      timeout.current = window.setTimeout(() => finish('Waktu habis'), 8000);
      recognition.start();
    } catch {
      stop();
      setFeedback('Mikrofon tidak tersedia');
    }
  }

  const reason = !supported ? 'Pengenalan suara tidak didukung browser ini' :
    denied ? 'Izin mikrofon ditolak. Periksa izin browser lalu muat ulang.' : '';
  return { listen, stop, listening, feedback, reason };
}

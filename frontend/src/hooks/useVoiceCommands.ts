'use client';

import { useEffect, useRef, useState } from 'react';
import { parseVoice, speak, type Command } from '@/lib/voice';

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

export function useVoiceCommands(execute: (command: Command, signal: AbortSignal) => string | Promise<string>) {
  const [listening, setListening] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  const current = useRef<Recognition | null>(null);
  const request = useRef<AbortController>();
  const timeout = useRef<number>();

  function cancel() {
    request.current?.abort();
    request.current = undefined;
    const active = current.current;
    current.current = null;
    window.clearTimeout(timeout.current);
    active?.abort();
    window.speechSynthesis?.cancel();
  }

  function announce(text: string, failed = false, audio = true) {
    setFeedback(failed ? '' : text);
    setError(failed ? text : '');
    if (audio) speak(text, window.speechSynthesis, window.SpeechSynthesisUtterance);
  }

  function stop(audio = false) {
    cancel();
    setListening(false);
    announce('Audio dan mikrofon dihentikan.', false, audio);
  }

  useEffect(() => {
    function key(event: KeyboardEvent) {
      if ((!current.current && !request.current) || event.key !== 'Escape' || (event.target instanceof Element &&
        event.target.closest('input, textarea, select, [contenteditable]'))) return;
      stop();
    }
    window.addEventListener('keydown',key);
    return () => { window.removeEventListener('keydown',key); cancel(); };
  }, []);

  async function run(command: Command) {
    cancel();
    setListening(false);
    const controller = new AbortController();
    request.current = controller;
    announce('Memproses perintah.');
    try {
      const result = await execute(command, controller.signal);
      if (!controller.signal.aborted) announce(result);
    } catch {
      if (!controller.signal.aborted) announce('Data tidak tersedia.', true);
    }
  }

  function listen(lang: string, deadline = Date.now() + 8000) {
    if (current.current) return stop(true);
    cancel();
    const Native = nativeRecognition();
    if (!Native) return announce('Pengenalan suara tidak didukung browser ini. Gunakan Ringkasan Suara.', true);
    function fail(text: string) {
      cancel();
      setListening(false);
      announce(text, true);
    }
    try {
      const recognition = new Native();
      current.current = recognition;
      recognition.lang = lang;
      recognition.continuous = false;
      recognition.interimResults = false;
      recognition.onresult = event => {
        if (current.current !== recognition) return;
        const action = parseVoice(event.results[0]?.[0]?.transcript ?? '');
        if (action) void run(action);
        else fail('Perintah tidak dikenali. Ucapkan bantuan.');
      };
      recognition.onerror = event => {
        if (current.current !== recognition) return;
        if (event.error === 'language-not-supported' && lang === 'id-ID') {
          cancel();
          return listen('en-US', deadline);
        }
        fail(['not-allowed','service-not-allowed'].includes(event.error) ? 'Izin mikrofon ditolak. Periksa izin browser.' :
          event.error === 'no-speech' ? 'Tidak ada suara.' : 'Pengenalan suara tidak tersedia.');
      };
      recognition.onend = () => {
        if (current.current === recognition) fail('Tidak ada suara.');
      };
      setListening(true);
      announce('Mendengarkan.', false, false);
      // Avoid transcribing our own prompt. Some engines never fire onend.
      let started = false;
      const begin = () => {
        if (started || current.current !== recognition) return;
        started = true;
        window.clearTimeout(timeout.current);
        window.speechSynthesis?.cancel();
        timeout.current = window.setTimeout(() => fail('Waktu habis. Tidak ada suara.'), deadline - Date.now());
        try { recognition.start(); } catch { fail('Mikrofon tidak tersedia.'); }
      };
      timeout.current = window.setTimeout(begin, Math.min(1500, deadline - Date.now()));
      speak('Mendengarkan.', window.speechSynthesis, window.SpeechSynthesisUtterance, begin);
    } catch {
      fail('Mikrofon tidak tersedia.');
    }
  }

  return { listen, stop, listening, feedback, error, brief: () => run({type:'report',value:'all'}) };
}

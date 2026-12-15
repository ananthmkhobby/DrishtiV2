"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, buddyListen, buddySpeak } from "@/lib/api";
import { onMute, setMuted, useMuted } from "@/lib/sound";
import { recordedLine } from "@/lib/voiceLines";

/** Sentences grouped into pieces of at most ~300 characters, never cutting a sentence in two (a very long one is cut at a comma). */
export function splitForSpeech(text: string, max = 300): string[] {
  const sentences = text.replace(/\s+/g, " ").trim().match(/[^.!?]+[.!?]*\s*/g) ?? [text];
  const pieces: string[] = [];
  let cur = "";
  const push = () => { if (cur.trim()) pieces.push(cur.trim()); cur = ""; };
  for (const raw of sentences) {
    let s = raw;
    while (s.length > max) {                       // one huge sentence: cut at the last comma that fits
      const at = s.lastIndexOf(",", max);
      const cut = at > 60 ? at + 1 : max;
      if (cur.length + cut > max) push();
      cur += s.slice(0, cut); push(); s = s.slice(cut);
    }
    if (cur.length + s.length > max) push();
    cur += s;
  }
  push();
  return pieces.length ? pieces : [text];
}

/**
 * The buddy's voice, best available first:
 *   1. a recorded fixed line (lib/voiceLines.ts): instant, offline
 *   2. the server's warm voice for live replies (needs a childId; the server keeps each clip, so repeats are instant)
 *   3. the browser's own text-to-speech: free, always works, plainer
 * Emojis are not read out.
 */
export function useSpeech(opts: { childId?: string } = {}) {
  const { childId } = opts;
  const enabled = !useMuted(); // one saved mute switch for the whole device (lib/sound.ts)
  const [speaking, setSpeaking] = useState(false);
  const [pending, setPending] = useState(false); // asked to speak, sound not started yet (a live reply takes a moment to arrive)
  const clip = useRef<HTMLAudioElement | null>(null);
  const turn = useRef(0); // each speak() and stop() starts a new turn, so a slow clip never plays over a newer one
  const supported = typeof window !== "undefined" && "speechSynthesis" in window;

  const stop = useCallback(() => {
    turn.current++;
    if (supported) window.speechSynthesis.cancel();
    if (clip.current) { clip.current.pause(); clip.current = null; }
    setSpeaking(false);
    setPending(false);
  }, [supported]);

  const speakWithDevice = useCallback((text: string) => {
    if (!supported) { setPending(false); return; }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/\p{Extended_Pictographic}/gu, "").replace(/\s+/g, " ").trim());
    const voices = window.speechSynthesis.getVoices();
    // The most natural English voice the device has: neural/enhanced ones first, then Google's, then any English one.
    const en = voices.filter((v) => /^en[-_]/i.test(v.lang));
    u.voice = en.find((v) => /natural|neural|premium|enhanced/i.test(v.name) && /IN|GB|US/i.test(v.lang))
      ?? en.find((v) => /google (uk|us|india)|veena|rishi|samantha|serena|karen|zira/i.test(v.name))
      ?? en.find((v) => /en[-_]IN/i.test(v.lang)) ?? en[0] ?? null;
    u.pitch = 1;
    u.rate = 1;      // normal, standard speaking speed
    u.onstart = () => setSpeaking(true);
    u.onend = u.onerror = () => setSpeaking(false);
    setSpeaking(true); setPending(false);
    window.speechSynthesis.speak(u);
  }, [supported]);

  const play = useCallback((url: string, fallback: string, revoke = false, onEnd?: () => void) => {
    const a = new Audio(url);
    clip.current = a;
    const failed = () => { if (clip.current === a) { clip.current = null; speakWithDevice(fallback); } };
    const done = () => { if (revoke) URL.revokeObjectURL(url); };
    a.onplaying = () => { setSpeaking(true); setPending(false); };
    a.onended = () => {
      done(); if (clip.current === a) clip.current = null;
      if (onEnd) { onEnd(); return; }   // another piece follows: stay "speaking" so nothing starts listening or looking in the gap
      setSpeaking(false);
    };
    // Not playable (file missing, or the browser blocked sound until a touch): fall back to the device voice.
    a.onerror = () => { done(); failed(); };
    a.play().catch(() => { done(); failed(); });
  }, [speakWithDevice]);

  /** Say a line: a recorded line's id ("wake") or any text. Text matching a recording plays the recording. */
  const speak = useCallback((idOrText: string, mood: string = "happy") => {
    if (!enabled) return;
    stop();
    setPending(true);
    const recorded = recordedLine(idOrText);
    if (recorded) { play(recorded, idOrText); return; }
    if (!childId || (typeof navigator !== "undefined" && navigator.onLine === false)) { speakWithDevice(idOrText); return; }
    const mine = turn.current;
    const parts = splitForSpeech(idOrText);
    // A long reply is spoken in pieces of a few sentences: the first starts after a second or two instead of waiting for the whole
    // thing, and the next piece is fetched while this one plays. If a piece cannot be fetched, the rest is read by the device voice.
    const fetchPart = (i: number) => {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 12000);
      return buddySpeak(childId, parts[i], mood, ctl.signal).finally(() => clearTimeout(timer));
    };
    const run = (i: number, ready: Promise<Blob>) => {
      const next = i + 1 < parts.length ? fetchPart(i + 1) : null;
      if (next) next.catch(() => undefined);   // a failure is handled when its turn comes
      ready
        .then((blob) => {
          if (mine !== turn.current) return;
          play(URL.createObjectURL(blob), parts.slice(i).join(" "), true, next ? () => {
            if (mine !== turn.current) return;
            setPending(true);
            run(i + 1, next);
          } : undefined);
        })
        .catch(() => { if (mine === turn.current) speakWithDevice(parts.slice(i).join(" ")); });
    };
    run(0, fetchPart(0));
  }, [enabled, childId, stop, play, speakWithDevice]);

  useEffect(() => onMute(stop), [stop]);
  useEffect(() => stop, [stop]);
  const toggle = () => { if (enabled) stop(); setMuted(enabled); };
  return { speak, stop, speaking, pending, enabled, toggle, supported };
}

interface Recognition {
  lang: string; interimResults: boolean; maxAlternatives: number;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onend: (() => void) | null; onerror: (() => void) | null;
  start(): void; stop(): void;
}

// Voice activity: how loud counts as speech, how long a pause ends the sentence, how long to wait for a first word.
const SPEECH_LEVEL = 0.025;      // RMS of the microphone signal, 0..1
const NOISE_MARGIN = 2.5;        // speech must be this many times louder than the room's background
const PAUSE_ENDS_MS = 1300;
const NO_SPEECH_MS = 6000;
const MAX_MS = 12000;

function pickMime(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"].find((m) => MediaRecorder.isTypeSupported(m));
}

/**
 * Tap the mic and talk; it stops by itself when you pause, sends the recording to the backend (Whisper on the device,
 * or in the cloud) and hands you the words. Works on the board's Chromium without internet access to Google, which the
 * browser's own speech recognition needs. Falls back to that browser feature where recording is not available.
 * Nothing is recorded or sent unless the child taps the mic (or hands-free mode is on).
 */
export function useListen(onText: (t: string) => void, opts: { childId?: string } = {}) {
  const { childId } = opts;
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [error, setError] = useState("");
  const stopper = useRef<(() => void) | null>(null);
  const alive = useRef(true);
  const onTextRef = useRef(onText);
  useEffect(() => { onTextRef.current = onText; });
  useEffect(() => { alive.current = true; return () => { alive.current = false; stopper.current?.(); }; }, []);

  const canRecord = typeof window !== "undefined" && !!childId && !!navigator.mediaDevices?.getUserMedia && !!pickMime();
  const Ctor = typeof window !== "undefined"
    ? ((window as unknown as Record<string, unknown>).SpeechRecognition ?? (window as unknown as Record<string, unknown>).webkitSpeechRecognition) as (new () => Recognition) | undefined
    : undefined;

  const startBrowser = useCallback(() => {
    if (!Ctor) return;
    const r = new Ctor();
    r.lang = "en-IN";
    r.interimResults = false;
    r.maxAlternatives = 1;
    r.onresult = (e) => { const t = e.results[0]?.[0]?.transcript; if (t) onTextRef.current(t); };
    r.onend = r.onerror = () => { stopper.current = null; setListening(false); };
    stopper.current = () => r.stop();
    setListening(true);
    r.start();
  }, [Ctor]);

  const startRecording = useCallback(async () => {
    const mime = pickMime();
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch {
      setError("Please allow the microphone so I can hear you.");
      return;
    }
    const rec = new MediaRecorder(stream, { mimeType: mime });
    const chunks: Blob[] = [];
    const ctx = new AudioContext();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(analyser);
    const buf = new Float32Array(analyser.fftSize);

    const t0 = performance.now();
    let heard = false, lastLoud = t0, floor = Infinity, cancelled = false, finished = false;
    const finish = (cancel: boolean) => {
      if (finished) return;
      finished = true; cancelled = cancel;
      clearInterval(timer);
      if (rec.state !== "inactive") rec.stop(); else cleanup();
    };
    function cleanup() { stream.getTracks().forEach((t) => t.stop()); void ctx.close(); }

    const timer = setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      const rms = Math.sqrt(sum / buf.length);
      const now = performance.now();
      if (now - t0 < 400) floor = Math.min(floor, rms);          // the first moments set the room's background level
      else if (rms > Math.max(SPEECH_LEVEL, floor * NOISE_MARGIN)) { heard = true; lastLoud = now; }
      if (heard && now - lastLoud > PAUSE_ENDS_MS) finish(false);
      else if (!heard && now - t0 > NO_SPEECH_MS) finish(true);
      else if (now - t0 > MAX_MS) finish(!heard);
    }, 100);

    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = async () => {
      cleanup();
      stopper.current = null;
      if (alive.current) setListening(false);
      if (cancelled || !heard || !chunks.length || !alive.current) return;
      setTranscribing(true);
      try {
        const r = await buddyListen(childId!, new Blob(chunks, { type: rec.mimeType || mime }));
        if (alive.current && r.text.trim()) onTextRef.current(r.text.trim());
      } catch (e) {
        if (alive.current) setError(e instanceof ApiError ? e.message : "I couldn't hear that. Try again!");
      } finally {
        if (alive.current) setTranscribing(false);
      }
    };
    stopper.current = () => finish(false);
    setListening(true);
    rec.start(250);
  }, [childId]);

  const start = useCallback(() => {
    if (listening || transcribing) return;
    window.speechSynthesis?.cancel();
    setError("");
    if (canRecord) void startRecording(); else startBrowser();
  }, [listening, transcribing, canRecord, startRecording, startBrowser]);
  const stop = useCallback(() => stopper.current?.(), []);
  return { supported: canRecord || !!Ctor, listening, transcribing, error, start, stop };
}

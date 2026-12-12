/**
 * Sound for the street: a spoken voice for directions and stories, a beacon ping that gets quicker and moves left or right as you get closer,
 * and a chime on arriving. All of it runs in the browser (speech synthesis and Web Audio): nothing is sent anywhere.
 */
export interface AudioSettings { voice: boolean; cues: boolean; mic: boolean }
export const DEFAULTS: AudioSettings = { voice: false, cues: false, mic: false };
const KEY = "drishti.audio";

export function loadSettings(): AudioSettings {
  try { return { ...DEFAULTS, ...(JSON.parse(localStorage.getItem(KEY) || "{}") as Partial<AudioSettings>) }; } catch { return DEFAULTS; }
}
export function saveSettings(s: AudioSettings) { try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* private mode: it just will not be remembered */ } }

export const canSpeak = () => typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";

interface Recognition { lang: string; interimResults: boolean; maxAlternatives: number; continuous: boolean; onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null; onend: (() => void) | null; onerror: (() => void) | null; start(): void; stop(): void; abort(): void }
export function recognitionCtor(): (new () => Recognition) | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

let preferred: SpeechSynthesisVoice | null | undefined;
function voice(): SpeechSynthesisVoice | null {
  if (preferred !== undefined && preferred !== null) return preferred;
  const all = window.speechSynthesis.getVoices();
  preferred = all.find((v) => /en[-_]IN/i.test(v.lang)) ?? all.find((v) => /^en/i.test(v.lang)) ?? null;
  return preferred;
}

/** Say something, replacing whatever is being said. Plain, a little slower than normal for young listeners. */
export function speak(text: string, opts: { rate?: number; queue?: boolean } = {}) {
  if (!canSpeak() || !text.trim()) return;
  const synth = window.speechSynthesis;
  if (!opts.queue) synth.cancel();
  const u = new SpeechSynthesisUtterance(text.replace(/\s+/g, " ").trim());
  const v = voice();
  if (v) { u.voice = v; u.lang = v.lang; } else u.lang = "en-IN";
  u.rate = opts.rate ?? 0.95; u.pitch = 1.05; u.volume = 1;
  synth.speak(u);
}
export function hush() { if (canSpeak()) window.speechSynthesis.cancel(); }

let ctx: AudioContext | null = null;
function audio(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const C = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!C) return null;
  ctx ??= new C();
  if (ctx.state === "suspended") void ctx.resume();
  return ctx;
}
/** Call from a tap: browsers only start sound after one. */
export function unlock() { audio(); }

/** One soft tone. `pan` is -1 (left) to 1 (right). */
function tone(freq: number, dur: number, pan: number, gain = 0.18, type: OscillatorType = "sine", at = 0) {
  const a = audio();
  if (!a) return;
  const t0 = a.currentTime + at;
  const o = a.createOscillator(), g = a.createGain();
  o.type = type; o.frequency.value = freq;
  g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(gain, t0 + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g);
  if (a.createStereoPanner) { const p = a.createStereoPanner(); p.pan.value = Math.max(-1, Math.min(1, pan)); g.connect(p); p.connect(a.destination); } else g.connect(a.destination);
  o.start(t0); o.stop(t0 + dur + 0.05);
}

/** The beacon ping: higher and quicker when you are closer; `bearing` is degrees, 0 straight ahead, positive to the right. Behind you it is lower and duller. */
export function ping(distance: number, bearing: number) {
  const rad = (bearing * Math.PI) / 180;
  const behind = Math.cos(rad) < -0.2;
  const near = 1 - Math.min(1, distance / 120);
  tone((behind ? 330 : 520) + near * 380, behind ? 0.22 : 0.14, Math.sin(rad), behind ? 0.12 : 0.2, behind ? "triangle" : "sine");
}
/** How long to wait before the next ping, in ms: from about 2.2 s far away down to 0.45 s close by. */
export const pingGap = (distance: number) => Math.round(450 + Math.min(1, distance / 120) * 1750);

export function chime() { [660, 880, 1320].forEach((f, i) => tone(f, 0.35, 0, 0.16, "sine", i * 0.11)); }
export function stampSound() { [523, 659, 784, 1047].forEach((f, i) => tone(f, 0.4, 0, 0.16, "triangle", i * 0.12)); }

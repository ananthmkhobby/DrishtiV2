/**
 * Drishti's boot melody, played with the Web Audio API so there is no audio file to license or download.
 * It is a short phrase in raga Bhoopali (C D E G A) over a soft drone: gentle, open and unhurried.
 * To use a recorded piece instead, play it in Splash.tsx and delete this file.
 */
const C4 = 261.63;
// Bhoopali degrees as semitones above the tonic: Sa Re Ga Pa Dha
const S = { Sa: 0, Re: 2, Ga: 4, Pa: 7, Dha: 9 };
const hz = (semi: number) => C4 * 2 ** (semi / 12);

// [note in semitones from middle C, start (s), length (s)]
const PHRASE: [number, number, number][] = [
  [S.Ga, 0.35, 0.5], [S.Pa, 0.85, 0.5], [S.Dha, 1.35, 0.5], [S.Pa + 12, 1.85, 0.7],
  [S.Dha, 2.6, 0.45], [S.Pa, 3.05, 0.45], [S.Ga, 3.5, 0.5], [S.Re, 4.0, 0.4], [S.Sa, 4.4, 1.6],
];
export const TUNE_SECONDS = 6.2;

export interface TunePlayer { stop(): void; setMuted(m: boolean): void; suspended(): boolean; resume(): Promise<void> }

export function playBootTune(muted: boolean): TunePlayer | null {
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) return null;
  const ctx = new Ctx();
  const master = ctx.createGain();
  master.gain.value = muted ? 0 : 0.5;

  // A soft echo gives the notes a little room, like a small temple hall.
  const echo = ctx.createDelay(1);
  echo.delayTime.value = 0.32;
  const fb = ctx.createGain();
  fb.gain.value = 0.35;
  const tone = ctx.createBiquadFilter();
  tone.type = "lowpass";
  tone.frequency.value = 2200;
  echo.connect(tone).connect(fb).connect(echo);
  const bus = ctx.createGain();
  bus.gain.value = 0.9;
  bus.connect(master);
  bus.connect(echo);
  tone.connect(master);
  master.connect(ctx.destination);

  const t0 = ctx.currentTime + 0.05;
  const note = (freq: number, at: number, len: number, level: number, type: OscillatorType = "triangle") => {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = type;
    o.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, t0 + at);
    g.gain.exponentialRampToValueAtTime(level, t0 + at + 0.04);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + at + len + 0.9);
    o.connect(g).connect(bus);
    o.start(t0 + at);
    o.stop(t0 + at + len + 1);
  };

  // Drone: Sa and Pa an octave down, fading in and out under the phrase (a tanpura's hum).
  [hz(-12), hz(-5)].forEach((f) => {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = "sine";
    o.frequency.value = f;
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.linearRampToValueAtTime(0.09, t0 + 1.2);
    g.gain.linearRampToValueAtTime(0.0001, t0 + TUNE_SECONDS - 0.2);
    o.connect(g).connect(bus);
    o.start(t0);
    o.stop(t0 + TUNE_SECONDS);
  });
  PHRASE.forEach(([semi, at, len]) => {
    const f = hz(semi);
    note(f, at, len, 0.22);
    note(f * 2, at, len, 0.05, "sine"); // a faint octave above for a bell-like shine
  });

  let stopped = false;
  ctx.resume().catch(() => undefined); // allowed at once on the kiosk; elsewhere stays suspended until a touch
  return {
    suspended: () => ctx.state === "suspended",
    resume: () => ctx.resume(),
    setMuted(m) { master.gain.setTargetAtTime(m ? 0 : 0.5, ctx.currentTime, 0.05); },
    stop() {
      if (stopped) return;
      stopped = true;
      master.gain.setTargetAtTime(0, ctx.currentTime, 0.12);
      setTimeout(() => ctx.close().catch(() => undefined), 700);
    },
  };
}

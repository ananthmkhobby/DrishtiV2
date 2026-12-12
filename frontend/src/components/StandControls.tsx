"use client";
import type { StandCommand } from "@/lib/standCommands";

export interface StandHealth { camera: boolean; mic: "ok" | "denied" | "unsupported"; wake: "on" | "off" | "unsupported" }

const Row = ({ ok, label, detail }: { ok: boolean | null; label: string; detail?: string }) => (
  <li className="flex items-start gap-3">
    <span className={`mt-0.5 grid size-6 shrink-0 place-items-center rounded-full text-sm font-bold ${ok === null ? "bg-paper text-muted" : ok ? "bg-good-bg text-good" : "bg-check-bg text-check"}`}>{ok === null ? "–" : ok ? "✓" : "!"}</span>
    <span><span className="font-semibold">{label}</span>{detail && <span className="block text-sm text-muted">{detail}</span>}</span>
  </li>
);

/** Shown in place of the prompter until the student presses Start: how to place the phone, and whether camera, mic and screen-lock are ready. */
export function StandSetup({ health, onStart, onExit }: { health: StandHealth; onStart: () => void; onExit: () => void }) {
  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-y-auto rounded-3xl bg-card p-5 ring-1 ring-line" aria-label="Set up the phone stand">
      <h2 className="text-2xl font-semibold">Set up your phone stand</h2>
      <p className="mt-1 text-muted">Put the phone upright where you can read it, with the front camera looking at you and your notebook on the desk in view. Write big and keep the page flat.</p>
      <ul className="mt-4 space-y-3">
        <Row ok={health.camera} label="Camera" detail={health.camera ? "I can see the desk." : "Allow the camera, or open this page over https."} />
        <Row ok={health.mic === "ok" ? true : health.mic === "denied" ? false : null} label="Voice"
          detail={health.mic === "ok" ? "Say hint, check, next, repeat or stop." : health.mic === "denied" ? "Allow the microphone to use your voice. You can still tap the buttons." : "This browser can't listen. You can tap the buttons instead (Chrome on Android works best)."} />
        <Row ok={health.wake === "on" ? true : null} label="Screen stays on" detail={health.wake === "unsupported" ? "Not supported here: set the phone's screen timeout to a few minutes." : "Turns on when you press Start."} />
      </ul>
      <button onClick={onStart} disabled={!health.camera} className="mt-5 h-16 w-full rounded-2xl bg-blue text-xl font-semibold text-white active:opacity-80 disabled:opacity-40">Start</button>
      <button onClick={onExit} className="mt-3 w-full text-center text-sm text-muted underline">Not now</button>
    </section>
  );
}

const CHIPS: { cmd: StandCommand; label: string; say: string }[] = [
  { cmd: "hint", label: "Hint", say: "hint" }, { cmd: "check", label: "Check", say: "check" },
  { cmd: "next", label: "Next", say: "next" }, { cmd: "repeat", label: "Repeat", say: "repeat" },
];

/** Under the camera while working: is it listening, what it last heard, and big buttons for when talking isn't convenient. */
export function StandBar({ listening, heard, micError, paused, onPause, onCommand }: {
  listening: boolean; heard: string; micError: "" | "denied" | "unsupported"; paused: boolean; onPause: () => void; onCommand: (c: StandCommand) => void;
}) {
  const state = micError === "denied" ? "Mic blocked" : micError === "unsupported" ? "Tap the buttons" : paused ? "Listening paused" : listening ? "Listening" : "Starting…";
  return (
    <section className="rounded-3xl bg-card p-3 ring-1 ring-line" aria-label="Phone stand controls">
      <div className="flex items-center justify-between gap-3 text-sm">
        <span className="flex items-center gap-2 font-semibold"><span className={`size-2.5 rounded-full ${listening && !paused ? "animate-pulse bg-good" : "bg-muted"}`} aria-hidden />{state}</span>
        {micError !== "unsupported" && micError !== "denied" && <button onClick={onPause} className="rounded-full bg-paper px-3 py-1 font-semibold">{paused ? "Listen again" : "Pause listening"}</button>}
      </div>
      {heard && <p className="mt-1 truncate text-sm text-muted">I heard: “{heard}”</p>}
      <div className="mt-2 grid grid-cols-4 gap-2">
        {CHIPS.map((c) => <button key={c.cmd} onClick={() => onCommand(c.cmd)} className="h-14 rounded-2xl bg-paper text-base font-semibold active:opacity-70">{c.label}</button>)}
      </div>
    </section>
  );
}

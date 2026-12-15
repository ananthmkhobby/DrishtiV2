"use client";
import { useState } from "react";
import type { StandCommand } from "@/lib/standCommands";

export interface StandHealth { camera: boolean; mic: "ok" | "denied" | "unsupported"; wake: "on" | "off" | "unsupported" }

const Row = ({ ok, label, detail }: { ok: boolean | null; label: string; detail?: string }) => (
  <li className="flex items-start gap-3">
    <span className={`mt-0.5 grid size-6 shrink-0 place-items-center rounded-full text-sm font-bold ${ok === null ? "bg-paper text-muted" : ok ? "bg-good-bg text-good" : "bg-check-bg text-check"}`}>{ok === null ? "–" : ok ? "✓" : "!"}</span>
    <span><span className="font-semibold">{label}</span>{detail && <span className="block text-sm text-muted">{detail}</span>}</span>
  </li>
);

/** Shown in place of the prompter until the student presses Start: how to place the phone, and whether camera, mic and screen-lock are ready. */
export interface BigScreen { claimed: boolean; connected: boolean; error: string; onClaim: (code: string) => Promise<boolean>; onCastTv?: () => void; castTvState?: string; nearby?: { id: string; label: string }[]; elsewhere?: boolean; onLookAgain?: () => void; onCast?: () => void; onPick?: (id: string) => Promise<boolean> }

export function StandSetup({ health, onStart, onExit, screen }: { health: StandHealth; onStart: () => void; onExit: () => void; screen?: BigScreen }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const origin = typeof window === "undefined" ? "" : window.location.origin;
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
      {screen && (
        <div className="mt-5 rounded-2xl bg-paper p-4">
          <p className="font-semibold">Show on a bigger screen <span className="font-normal text-muted">(optional)</span></p>
          <p className="mt-1 text-sm text-muted">On a TV or laptop, open <b>{origin ? `${origin.replace(/^https?:\/\//, "")}/tv` : "this site's /tv page"}</b>. It shows a name and a 6-digit code. Tap its name below, or type the code. The phone keeps the camera and voice; the big screen shows the question.</p>
          {!screen.claimed && screen.nearby && screen.nearby.length > 0 && (
            <div className="mt-3">
              <p className="text-sm font-semibold">Screens near you</p>
              <div className="mt-1 flex flex-wrap gap-2">
                {screen.nearby.map((n) => (
                  <button key={n.id} disabled={busy} onClick={async () => { setBusy(true); await screen.onPick?.(n.id); setBusy(false); }}
                    className="h-12 rounded-xl bg-ink px-4 font-semibold text-white active:opacity-80 disabled:opacity-40">Connect to {n.label}</button>
                ))}
              </div>
              <p className="mt-1 text-xs text-muted">Check the name matches the one on the TV. Or type its code below.</p>
            </div>
          )}
          {!screen.claimed && screen.nearby && screen.nearby.length === 0 && (
            <div className="mt-3 rounded-xl bg-white p-3 text-sm ring-1 ring-line">
              <p className="font-semibold">No screen found near you yet</p>
              <p className="mt-1 text-muted">
                {screen.elsewhere
                  ? "A screen is waiting, but it isn't on this phone's Wi-Fi. If the phone is on mobile data, switch it to the same Wi-Fi as the TV, or type the code shown on the TV."
                  : `Open ${origin ? `${origin.replace(/^https?:\/\//, "")}/tv` : "/tv"} on the TV or laptop and keep this phone on the same Wi-Fi (not mobile data). Or type the code shown on the TV.`}
              </p>
              <button onClick={screen.onLookAgain} className="mt-2 rounded-full bg-paper px-4 py-2 font-semibold active:opacity-70">Look again</button>
            </div>
          )}
          {screen.claimed ? (
            <p className="mt-2 text-sm font-semibold text-good">{screen.connected ? "Connected to the screen ✓" : "Paired. Waiting for the screen…"} <span className="font-normal text-muted">Enter a new code to switch screens.</span></p>
          ) : null}
          <form className="mt-2 flex gap-2" onSubmit={async (e) => { e.preventDefault(); setBusy(true); if (await screen.onClaim(code)) setCode(""); setBusy(false); }}>
            <input value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} inputMode="numeric" autoComplete="off" placeholder="6-digit code" aria-label="Code shown on the screen"
              className="h-12 min-w-0 flex-1 rounded-xl bg-white px-3 text-lg tracking-widest ring-1 ring-line" />
            <button type="submit" disabled={code.length !== 6 || busy} className="h-12 rounded-xl bg-ink px-4 font-semibold text-white disabled:opacity-40">{busy ? "…" : "Connect"}</button>
          </form>
          {screen.error && <p className="mt-2 text-sm text-wrong" role="alert">{screen.error}</p>}
          {screen.onCastTv && (
            <div className="mt-3 rounded-xl bg-white p-3 ring-1 ring-line">
              <p className="text-sm font-semibold">Cast to a Chromecast or Google TV</p>
              <p className="mt-1 text-sm text-muted">The TV shows the question, hints and help. This phone keeps the camera on your notebook.</p>
              <button onClick={screen.onCastTv} className="mt-2 h-12 w-full rounded-xl bg-blue font-semibold text-white active:opacity-80">📺 Cast to TV</button>
              {screen.castTvState && <p className="mt-2 text-sm text-muted" role="status">{screen.castTvState}</p>}
            </div>
          )}
          {screen.onCast && (
            <div className="mt-3 rounded-xl bg-white p-3 ring-1 ring-line">
              <p className="text-sm font-semibold">Mirroring this phone to a TV?</p>
              <p className="mt-1 text-sm text-muted">Turn the phone sideways, tap Cast view, then mirror. The TV shows a clean big-screen page and the phone keeps the camera and voice.</p>
              <button onClick={screen.onCast} className="mt-2 h-12 w-full rounded-xl bg-ink font-semibold text-white active:opacity-80">📺 Open cast view</button>
            </div>
          )}
        </div>
      )}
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

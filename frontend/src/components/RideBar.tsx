"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import type { MetroStop, Neighbourhood3D, RideInfo, RideMode } from "@/lib/neighbourhood3d";

const MODES: { id: RideMode; emoji: string; label: string; hint: string }[] = [
  { id: "walk", emoji: "\u{1F6B6}", label: "Walk", hint: "On foot" },
  { id: "cycle", emoji: "\u{1F6B2}", label: "Cycle", hint: "By cycle" },
  { id: "auto", emoji: "\u{1F6FA}", label: "Auto", hint: "By auto" },
];

/** The metro line as a strip of stations: the one you are at, the one you are heading for, and the ones between. */
function RouteStrip({ stops, here, to, vertical = false }: { stops: MetroStop[]; here: number; to?: number; vertical?: boolean }) {
  const lo = to === undefined ? -1 : Math.min(here, to), hi = to === undefined ? -1 : Math.max(here, to);
  return (
    <ol aria-hidden className={vertical ? "flex flex-col" : "flex items-center"}>
      {stops.map((s, i) => {
        const on = i >= lo && i <= hi, end = i === here || i === to;
        return (
          <li key={s.name} className={vertical ? "flex items-center gap-2" : "flex items-center"}>
            <span className={`block rounded-full border-2 ${end ? "h-3.5 w-3.5 border-white bg-[#f6c63a]" : on ? "h-2.5 w-2.5 border-white bg-white" : "h-2.5 w-2.5 border-[#e3c9ff]/60 bg-transparent"}`} />
            {i < stops.length - 1 && <span className={`block ${vertical ? "ml-[5px] h-4 w-0.5" : "h-0.5 w-8 sm:w-12"} ${i >= lo && i < hi ? "bg-white" : "bg-[#e3c9ff]/40"}`} />}
          </li>
        );
      })}
    </ol>
  );
}

/**
 * How to get about the street: on foot, by cycle, by auto-rickshaw, or on the metro between stations. Only the child's own view changes;
 * nobody else is told how they are travelling, and it costs nothing (no money, no scores). While getting on or off a vehicle the buttons
 * rest (`busy`) so a second tap cannot start a second move.
 */
export function RideBar({ engine, mode, onMode, onMetro, ride, busy = false }: { engine: RefObject<Neighbourhood3D | null>; mode: RideMode; onMode: (m: RideMode) => void; onMetro: (stop: number, name: string) => void; ride: RideInfo | null; busy?: boolean }) {
  const [menu, setMenu] = useState<{ stops: MetroStop[]; here: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const riding = !!ride, locked = riding || busy;
  useEffect(() => {
    if (!menu) return;
    const out = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setMenu(null); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setMenu(null); };
    document.addEventListener("pointerdown", out); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", out); document.removeEventListener("keydown", esc); };
  }, [menu]);
  const open = () => { const e = engine.current; setMenu(menu ? null : { stops: e?.metroStops() ?? [], here: e?.nearestStop() ?? 0 }); };
  return (
    <div ref={box} className="absolute bottom-[6.3rem] left-3 z-20 flex flex-col items-start gap-1.5 sm:bottom-[6.1rem]">
      {menu && !locked && (
        <div role="menu" aria-label="Ride the metro to" className="w-[min(18rem,calc(100vw-1.5rem))] rounded-2xl bg-[#3b1f56] p-2 text-white shadow-xl">
          <p className="px-2 pb-1.5 text-xs font-bold tracking-wider text-[#e3c9ff]">{"\u{1F687}"} NAMMA METRO · WHERE TO?</p>
          <div className="flex gap-2">
            <div className="flex flex-col py-3.5 pl-2"><RouteStrip stops={menu.stops} here={menu.here} vertical /></div>
            <div className="flex flex-1 flex-col gap-1">
              {menu.stops.map((s, i) => i === menu.here ? (
                <div key={s.name} className="flex min-h-12 flex-col justify-center rounded-xl border border-dashed border-[#e3c9ff]/50 px-3 py-1.5">
                  <span className="text-sm font-bold">{s.name}</span>
                  <span className="text-xs font-semibold text-[#f6c63a]">You are here</span>
                </div>
              ) : (
                <button key={s.name} role="menuitem" onClick={() => { setMenu(null); onMetro(i, s.name); }}
                  className="flex min-h-12 flex-col justify-center rounded-xl bg-white/10 px-3 py-1.5 text-left active:scale-[0.98] hover:bg-white/20 focus-visible:bg-white/20">
                  <span className="text-sm font-bold">{s.name}</span>
                  <span className="text-xs text-[#e3c9ff]">{s.kn}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
      <div role="group" aria-label="How you get about" className="flex items-center gap-1.5">
        {MODES.map((m) => (
          <button key={m.id} aria-pressed={mode === m.id} disabled={locked} title={m.hint} onClick={() => { setMenu(null); onMode(m.id); }}
            className={`h-11 min-w-11 rounded-xl px-2.5 text-sm font-bold shadow transition-opacity disabled:opacity-50 sm:px-3 ${mode === m.id ? "bg-[#f6c63a] text-[#3a2412] ring-2 ring-[#3a2412]/30" : "bg-white/90"}`}>
            <span aria-hidden className="text-base">{m.emoji}</span><span className="sr-only sm:not-sr-only"> {m.label}</span>
          </button>
        ))}
        <button aria-expanded={!!menu} aria-haspopup="menu" disabled={locked} title="Ride the metro" onClick={open}
          className={`h-11 min-w-11 rounded-xl px-2.5 text-sm font-bold shadow transition-opacity disabled:opacity-50 sm:px-3 ${menu ? "bg-[#7b3fa0] text-white" : "bg-[#efe3fb] text-[#3b1f56]"}`}>
          <span aria-hidden className="text-base">{"\u{1F687}"}</span><span className="sr-only sm:not-sr-only"> Metro</span>
        </button>
      </div>
    </div>
  );
}

/** A few words for what is happening right now while getting on or off a vehicle ("Getting into the auto"). */
export function StageChip({ text }: { text: string }) {
  return (
    <p role="status" aria-live="polite" className="pointer-events-none absolute top-24 left-1/2 z-20 flex max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-2 rounded-full bg-[#1e1a28]/92 px-4 py-2 text-sm font-bold text-white shadow-lg">
      <span aria-hidden className="h-2 w-2 animate-pulse rounded-full bg-[#f6c63a]" />{text}
    </p>
  );
}

/** The sign that says where the train is going while the child rides it, what is happening now, and a way to skip the trip. */
export function RideBanner({ ride, stops, stage, onSkip }: { ride: RideInfo; stops?: MetroStop[]; stage?: string | null; onSkip?: () => void }) {
  const here = stops?.findIndex((s) => s.name === ride.from) ?? -1, to = stops?.findIndex((s) => s.name === ride.to) ?? -1;
  return (
    <div role="status" className="absolute top-24 left-1/2 z-20 w-[min(22rem,calc(100%-1.5rem))] -translate-x-1/2 rounded-2xl bg-[#3b1f56]/95 px-4 py-2.5 text-center text-white shadow-xl">
      <p className="text-xs font-bold tracking-[0.2em] text-[#e3c9ff]">{"\u{1F687}"} NAMMA METRO · {ride.arrived ? "YOU HAVE ARRIVED" : "NEXT STOP"}</p>
      <p className="text-xl font-bold leading-tight">{ride.to}</p>
      <p className="text-sm text-[#e3c9ff]">{ride.kn}</p>
      {stops && here >= 0 && to >= 0 && <div className="mt-1.5 flex justify-center"><RouteStrip stops={stops} here={here} to={to} /></div>}
      {stage && <p className="mt-1.5 text-sm font-semibold text-[#f6c63a]">{stage}</p>}
      {onSkip && <button type="button" onClick={onSkip} className="pointer-events-auto mt-2 min-h-9 rounded-full bg-white/20 px-4 py-1.5 text-sm font-bold text-white active:scale-95">Skip trip ›</button>}
    </div>
  );
}

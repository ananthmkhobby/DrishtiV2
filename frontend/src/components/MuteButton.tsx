"use client";
import { usePathname } from "next/navigation";
import { useSyncExternalStore } from "react";
import { setMuted, useMuted } from "@/lib/sound";

// Pages with no sound of their own (the parent area, the sign-up form, the big-screen page, the friends street): the button would only sit on top of their content.
// A screen that draws its own sound button (the buddy room) asks this one to step aside, so there are never two on screen.
let stepAside = false;
const listeners = new Set<() => void>();
export function setMuteButtonHidden(hidden: boolean) { stepAside = hidden; listeners.forEach((l) => l()); }
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };

const QUIET = ["/guardian", "/register", "/display", "/privacy", "/terms", "/town"];

/** One mute switch on every page: silences the buddy's voice and the music at once, and is remembered on this device. */
export function MuteButton() {
  const muted = useMuted();
  const hidden = useSyncExternalStore(subscribe, () => stepAside, () => false);
  const path = usePathname() ?? "";
  if (hidden || QUIET.some((p) => path === p || path.startsWith(p + "/"))) return null;
  // On the 3D street the top right belongs to the "Me" menu, so the switch sits at the lower right there.
    // On the learn page the corner above the question card is free; its header row leaves room for the button.
    const spot = path.startsWith("/neighbourhood") ? "bottom-24 right-3" : path.startsWith("/learn") ? "top-3 right-3" : "top-[4.5rem] right-3";
  return (
    <button onClick={() => setMuted(!muted)} aria-label={muted ? "Unmute sound" : "Mute sound"} aria-pressed={muted} title={muted ? "Sound is off" : "Sound is on"}
      className={`fixed ${spot} z-[60] grid size-11 place-items-center rounded-full bg-black/35 text-xl text-white shadow-md ring-1 ring-white/25 backdrop-blur-md transition hover:bg-black/50 active:scale-95`}>
      {muted ? "🔇" : "🔊"}
    </button>
  );
}

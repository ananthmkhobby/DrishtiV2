"use client";
import { setMuted, useMuted } from "@/lib/sound";

/** One mute switch on every page: silences the buddy's voice and the music at once, and is remembered on this device. */
export function MuteButton() {
  const muted = useMuted();
  return (
    <button onClick={() => setMuted(!muted)} aria-label={muted ? "Unmute sound" : "Mute sound"} aria-pressed={muted} title={muted ? "Sound is off" : "Sound is on"}
      className="fixed right-3 top-[4.5rem] z-[60] grid size-11 place-items-center rounded-full bg-white/90 text-xl shadow-md ring-1 ring-black/10 backdrop-blur transition active:scale-95">
      {muted ? "🔇" : "🔊"}
    </button>
  );
}

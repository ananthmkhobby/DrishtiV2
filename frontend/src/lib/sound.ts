"use client";
import { useSyncExternalStore } from "react";

/**
 * One mute switch for everything Drishti plays: the buddy's voice and the boot melody.
 * Saved on the device, so it stays muted across restarts until someone turns it back on.
 */
const KEY = "drishti.muted";
const listeners = new Set<() => void>();
const stoppers = new Set<() => void>();

/** Players of recorded audio register here so muting silences them at once. Returns the unregister function. */
export function onMute(stop: () => void): () => void {
  stoppers.add(stop);
  return () => { stoppers.delete(stop); };
}

function read(): boolean {
  try { return localStorage.getItem(KEY) === "1"; } catch { return false; }
}

export function setMuted(muted: boolean): void {
  try { localStorage.setItem(KEY, muted ? "1" : "0"); } catch { /* storage disabled: mute lasts until reload */ }
  if (muted && typeof window !== "undefined") { window.speechSynthesis?.cancel(); stoppers.forEach((s) => s()); }
  listeners.forEach((l) => l());
}

export function isMuted(): boolean { return read(); }

export function useMuted(): boolean {
  return useSyncExternalStore(
    (cb) => { listeners.add(cb); window.addEventListener("storage", cb); return () => { listeners.delete(cb); window.removeEventListener("storage", cb); }; },
    read,
    () => false,
  );
}

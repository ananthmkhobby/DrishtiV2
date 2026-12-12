"use client";
import { useEffect, useState } from "react";

/** Keeps the screen on while `on` is true (a phone on a stand would otherwise lock mid-question). Re-asks when the tab comes back. */
export function useWakeLock(on: boolean) {
  const [active, setActive] = useState(false);
  useEffect(() => {
    if (!on || typeof navigator === "undefined" || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let live = true;
    const ask = async () => {
      try {
        lock = await navigator.wakeLock.request("screen");
        if (!live) { void lock.release(); return; }
        setActive(true);
        lock.addEventListener("release", () => setActive(false));
      } catch { setActive(false); }
    };
    const again = () => { if (document.visibilityState === "visible" && (!lock || lock.released)) void ask(); };
    void ask();
    document.addEventListener("visibilitychange", again);
    return () => { live = false; document.removeEventListener("visibilitychange", again); void lock?.release(); setActive(false); };
  }, [on]);
  return { supported: typeof navigator !== "undefined" && "wakeLock" in navigator, active };
}

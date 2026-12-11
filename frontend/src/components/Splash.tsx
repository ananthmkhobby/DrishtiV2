"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { Buddy } from "@/components/Buddy";
import { playBootTune, TUNE_SECONDS, type TunePlayer } from "@/lib/bootTune";
import { setMuted, useMuted } from "@/lib/sound";
import { MuteButton } from "./MuteButton";

const SEEN = "drishti.splashed"; // per browser session: the kiosk starts a fresh one at every boot

/**
 * Opening screen with the boot melody. Shows once when the device starts (and only on the device's home screen,
 * never on the parent's registration pages). Touch anywhere to skip. The speaker button is the same saved mute
 * switch the buddy uses.
 */
export function SplashGate({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [show, setShow] = useState<boolean | null>(null);
  useEffect(() => {
    let seen = false;
    try { seen = sessionStorage.getItem(SEEN) === "1"; } catch { /* no storage: show it every load */ }
    // eslint-disable-next-line react-hooks/set-state-in-effect -- sessionStorage is only readable after mount
    setShow(path === "/" && !seen);
  }, [path]);
  const done = useCallback(() => {
    try { sessionStorage.setItem(SEEN, "1"); } catch { /* ignore */ }
    setShow(false);
  }, []);
  if (show === null) return <div className="kid-classic h-full" />; // same colour as the splash: no flash while we decide
  if (show) return <Splash onDone={done} />;
  return <>{children}<MuteButton /></>;
}

function Splash({ onDone }: { onDone: () => void }) {
  const muted = useMuted();
  const tune = useRef<TunePlayer | null>(null);
  const mutedNow = useRef(muted);
  const [leaving, setLeaving] = useState(false);
  const [blocked, setBlocked] = useState(false); // the browser held the sound back until the first touch

  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const leave = useCallback(() => {
    clearTimeout(timer.current);
    tune.current?.stop();
    setLeaving(true);
    setTimeout(onDone, 450);
  }, [onDone]);
  const schedule = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(leave, (TUNE_SECONDS - 0.4) * 1000);
  }, [leave]);

  useEffect(() => { mutedNow.current = muted; tune.current?.setMuted(muted); }, [muted]);

  useEffect(() => {
    const t = playBootTune(mutedNow.current);
    tune.current = t;
    schedule();
    // The browser may hold the sound back until the first touch (the kiosk build is started without that rule).
    const check = setTimeout(() => setBlocked(!!t && !mutedNow.current && t.suspended()), 400);
    return () => { clearTimeout(timer.current); clearTimeout(check); t?.stop(); };
  }, [schedule]);

  // First touch while the sound is held back: start the music instead of skipping the splash.
  function touch() {
    if (blocked && tune.current) {
      tune.current.resume().then(() => { setBlocked(false); schedule(); }).catch(leave);
      return;
    }
    leave();
  }

  return (
    <div className={`kid-classic relative flex h-full w-full flex-col items-center justify-center overflow-hidden ${leaving ? "splash-leaving" : ""}`}
      onPointerDown={touch} role="presentation">
      {Array.from({ length: 36 }, (_, i) => (
        <span key={i} className="absolute rounded-full bg-[#f6efdd]" style={{
          left: `${(i * 53) % 100}%`, top: `${(i * 37) % 100}%`, width: 1 + (i % 3), height: 1 + (i % 3), opacity: 0.12 + (i % 5) * 0.08,
        }} />
      ))}
      <div className="relative grid w-[min(48vw,40vh)] place-items-center">
        <span className="splash-ring absolute inset-0 rounded-full border border-[#d4af6a]/60" />
        <span className="splash-ring absolute inset-0 rounded-full border border-[#d4af6a]/40" style={{ animationDelay: "1.5s" }} />
        <div className="splash-buddy w-full"><Buddy mood="happy" /></div>
      </div>
      <h1 className="splash-word serif mt-10 text-7xl tracking-[0.12em] text-[#f6efdd]">Drishti</h1>
      <div className="splash-tag mt-4 flex flex-col items-center gap-3"><div className="gold-rule w-44" /><p className="eyebrow">Your friendly learning buddy</p></div>
      <button onPointerDown={(e) => { e.stopPropagation(); setMuted(!muted); }} aria-label={muted ? "Unmute" : "Mute"}
        className="classic-card absolute right-5 top-5 grid size-12 place-items-center rounded-full text-xl">{muted ? "🔇" : "🔊"}</button>
      {blocked && <p className="serif absolute bottom-8 text-[#e9d4a1]/70 italic">Touch the screen to hear the music</p>}
    </div>
  );
}

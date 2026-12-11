"use client";
import { useEffect, useState } from "react";
import { TownPreview } from "@/components/Town";

const ROMAN: Record<number, string> = { 0: "XII", 3: "III", 6: "VI", 9: "IX" };

/** A classic dial: gold hairline ring, fine minute ticks, roman numerals at the quarters, and a sweeping second hand. */
export function AnalogClock({ now }: { now: Date }) {
  const s = now.getSeconds() + now.getMilliseconds() / 1000;
  const m = now.getMinutes() + s / 60;
  const h = (now.getHours() % 12) + m / 60;
  const hand = (deg: number, len: number, w: number, color: string, tail = 0) => (
    <line x1="100" y1={100 + tail} x2="100" y2={100 - len} stroke={color} strokeWidth={w} strokeLinecap="round" transform={`rotate(${deg} 100 100)`} />
  );
  return (
    <svg viewBox="0 0 200 200" role="img" aria-label={`The time is ${now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`} className="size-full drop-shadow-[0_10px_30px_rgba(0,0,0,0.5)]">
      <defs>
        <radialGradient id="face" cx="50%" cy="38%" r="75%"><stop offset="0%" stopColor="#1d2257" /><stop offset="100%" stopColor="#0a0d27" /></radialGradient>
        <linearGradient id="rim" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor="#f1dca3" /><stop offset="50%" stopColor="#b8924a" /><stop offset="100%" stopColor="#e9d4a1" /></linearGradient>
      </defs>
      <circle cx="100" cy="100" r="97" fill="url(#rim)" />
      <circle cx="100" cy="100" r="93.5" fill="url(#face)" />
      <circle cx="100" cy="100" r="88" fill="none" stroke="#d4af6a" strokeOpacity="0.25" strokeWidth="0.6" />
      {Array.from({ length: 60 }, (_, i) => {
        const major = i % 5 === 0;
        return <line key={i} x1="100" y1={major ? 10 : 11.5} x2="100" y2={major ? 19 : 15} stroke={major ? "#e9d4a1" : "#d4af6a"} strokeOpacity={major ? 1 : 0.55} strokeWidth={major ? 1.6 : 0.7} transform={`rotate(${i * 6} 100 100)`} />;
      })}
      {Object.entries(ROMAN).map(([k, t]) => {
        const a = (Number(k) * 30 * Math.PI) / 180;
        return <text key={k} x={100 + Math.sin(a) * 68} y={100 - Math.cos(a) * 68 + 5} textAnchor="middle" fontSize="15" fill="#f6efdd" fontFamily="Iowan Old Style, Palatino, Georgia, serif" letterSpacing="1">{t}</text>;
      })}
      {hand(h * 30, 48, 4.2, "#f6efdd", 8)}
      {hand(m * 6, 70, 2.8, "#f6efdd", 10)}
      {hand(s * 6, 78, 1, "#d4af6a", 18)}
      <circle cx="100" cy="100" r="4.5" fill="#d4af6a" />
      <circle cx="100" cy="100" r="1.8" fill="#0a0d27" />
    </svg>
  );
}

/** Shown when nobody is using the device: a classic clock on a midnight sky, the date, and a sleeping buddy. Any touch wakes it. */
export function Screensaver({ onWake, onTown }: { onWake: () => void; onTown: () => void }) {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the clock is only readable after mount
    setNow(new Date());
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return (
    <div className="kid-classic relative flex h-full w-full flex-col items-center justify-center gap-4 overflow-hidden">
      <button onPointerDown={onWake} onKeyDown={onWake} aria-label="Wake up Drishti" className="absolute inset-0 cursor-pointer" />
      {Array.from({ length: 40 }, (_, i) => (
        <span key={i} className="pointer-events-none absolute rounded-full bg-[#f6efdd]" style={{
          left: `${(i * 53) % 100}%`, top: `${(i * 37) % 100}%`, width: 1 + (i % 3), height: 1 + (i % 3), opacity: 0.12 + (i % 5) * 0.08,
        }} />
      ))}
      <div className="classic-rise pointer-events-none w-[min(44vw,36vh)]">{now ? <AnalogClock now={now} /> : <div className="aspect-square" />}</div>
      <div className="classic-rise pointer-events-none text-center" style={{ animationDelay: "0.15s" }}>
        <p className="eyebrow">{now?.toLocaleDateString(undefined, { weekday: "long" })}</p>
        <p className="serif mt-1 text-2xl tracking-wide text-[#f6efdd]">{now?.toLocaleDateString(undefined, { day: "numeric", month: "long" })}</p>
      </div>
      <div className="relative w-[min(86vw,720px)]">
        <div onClick={onTown} className="cursor-pointer"><TownPreview /></div>
        <div className="mt-3 flex flex-wrap justify-center gap-3">
          <button onClick={onWake} className="relative z-10 rounded-full bg-[#f6efdd] px-6 py-3 text-sm font-bold uppercase tracking-[0.14em] text-[#1a1a3a] shadow-lg transition active:scale-95">
            Enter Drishti <span className="ml-1 font-medium normal-case tracking-normal opacity-70">talk · homework</span>
          </button>
          <button onClick={onTown} className="relative z-10 rounded-full bg-[#d4af6a] px-6 py-3 text-sm font-bold uppercase tracking-[0.14em] text-[#2a1d05] shadow-lg transition active:scale-95">
            Visit Namma Bengaluru
          </button>
        </div>
      </div>
      <p className="serif classic-breathe pointer-events-none text-base italic text-[#e9d4a1]">Pick one, then choose who you are</p>
    </div>
  );
}

"use client";
import { useEffect, useRef, useState } from "react";

export type Mood = "happy" | "excited" | "thinking" | "curious" | "proud" | "gentle";

/**
 * The buddy's face. Eyes follow the pointer, blink on their own, the mouth moves while it talks, and it can sleep
 * (screensaver). mood changes the brows and mouth. Pure SVG + CSS, so it works offline and stays sharp at any size.
 */
export function Buddy({ mood = "happy", talking = false, sleeping = false, className = "" }: {
  mood?: Mood; talking?: boolean; sleeping?: boolean; className?: string;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [look, setLook] = useState({ x: 0, y: 0 });

  useEffect(() => {
    if (sleeping) return;
    let raf = 0;
    const move = (e: PointerEvent) => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const r = ref.current?.getBoundingClientRect();
        if (!r) return;
        const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height * 0.45);
        const d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 300);
        setLook({ x: (dx / d) * 6 * k, y: (dy / d) * 5 * k });
      });
    };
    window.addEventListener("pointermove", move);
    return () => { window.removeEventListener("pointermove", move); cancelAnimationFrame(raf); };
  }, [sleeping]);

  const eyeY = mood === "thinking" ? 84 : 90;
  const brow = {
    happy: [["M52 66 Q66 60 80 66", "M120 66 Q134 60 148 66"]],
    excited: [["M52 62 Q66 52 80 62", "M120 62 Q134 52 148 62"]],
    thinking: [["M52 68 Q66 66 80 64", "M120 58 Q134 54 148 60"]],
    curious: [["M52 66 Q66 62 80 66", "M120 56 Q134 50 148 58"]],
    proud: [["M52 64 Q66 58 80 64", "M120 64 Q134 58 148 64"]],
    gentle: [["M52 62 Q66 68 80 66", "M120 66 Q134 68 148 62"]],
  }[mood][0];
  const smile = {
    happy: "M70 124 Q100 152 130 124",
    excited: "M62 120 Q100 168 138 120 Q100 130 62 120Z",
    thinking: "M88 134 Q100 130 112 136",
    curious: "M76 130 Q100 146 126 126",
    proud: "M66 122 Q100 158 134 122",
    gentle: "M78 130 Q100 142 122 130",
  }[mood];
  const filled = mood === "excited";

  return (
    <svg ref={ref} viewBox="0 0 200 200" role="img" aria-label={sleeping ? "Buddy is sleeping" : "Buddy"} className={`${sleeping ? "" : "buddy-float"} ${className}`}>
      <defs>
        <radialGradient id="bd-body" cx="38%" cy="30%" r="80%">
          <stop offset="0" stopColor="#fff3a8" /><stop offset="0.55" stopColor="#ffd34d" /><stop offset="1" stopColor="#f5a623" />
        </radialGradient>
        <radialGradient id="bd-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0" stopColor="#ffd34d" stopOpacity="0.45" /><stop offset="1" stopColor="#ffd34d" stopOpacity="0" />
        </radialGradient>
      </defs>
      <circle cx="100" cy="100" r="98" fill="url(#bd-glow)" />
      <ellipse cx="100" cy="188" rx="46" ry="6" fill="#000" opacity="0.18" />
      <circle cx="100" cy="100" r="82" fill="url(#bd-body)" />
      <ellipse cx="72" cy="52" rx="26" ry="14" fill="#fff" opacity="0.35" transform="rotate(-24 72 52)" />
      <circle cx="46" cy="116" r="12" fill="#ff8fa3" opacity="0.55" />
      <circle cx="154" cy="116" r="12" fill="#ff8fa3" opacity="0.55" />

      {sleeping ? (
        <g fill="none" stroke="#5a3a00" strokeWidth="5" strokeLinecap="round">
          <path d="M56 92 Q70 102 84 92" /><path d="M116 92 Q130 102 144 92" />
          <path d="M84 130 Q100 138 116 130" strokeWidth="4" />
        </g>
      ) : (
        <>
          <g fill="none" stroke="#7a4b00" strokeWidth="4.5" strokeLinecap="round">
            <path d={brow[0]} /><path d={brow[1]} />
          </g>
          {[72, 128].map((cx) => (
            <g key={cx} className="buddy-blink">
              <ellipse cx={cx} cy={eyeY} rx="17" ry="20" fill="#fff" />
              <circle cx={cx + look.x} cy={eyeY + look.y} r="9.5" fill="#2a1a00" />
              <circle cx={cx + look.x + 3.5} cy={eyeY + look.y - 3.5} r="3" fill="#fff" />
            </g>
          ))}
          {talking ? (
            <ellipse className="buddy-talk" cx="100" cy="134" rx="20" ry="14" fill="#7a1f2b" />
          ) : (
            <path d={smile} fill={filled ? "#7a1f2b" : "none"} stroke="#7a1f2b" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" />
          )}
          {filled && !talking && <path d="M80 134 Q100 146 120 134 Q100 140 80 134Z" fill="#ff7a8a" />}
        </>
      )}
      {sleeping && (
        <g fill="#fff" fontWeight="700" fontFamily="ui-rounded, system-ui">
          <text x="150" y="60" fontSize="22" className="buddy-zzz">z</text>
          <text x="160" y="46" fontSize="16" className="buddy-zzz" style={{ animationDelay: "1s" }}>z</text>
        </g>
      )}
    </svg>
  );
}

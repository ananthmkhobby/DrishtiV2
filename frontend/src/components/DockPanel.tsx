"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";

/**
 * A small window that stays out of the way: only its handle shows until the pointer comes to it (or it is tapped), then the panel opens.
 *
 *   - Mouse: moving onto the handle opens it for a peek; moving away closes it a moment later.
 *   - Click or tap on the handle keeps it open (and closes it again). A tap or click anywhere else, or Escape, closes it.
 *   - Keyboard: the handle is a button (aria-expanded); keeping focus inside the panel keeps it open.
 *   - It opens briefly when the page first appears (`hint`) so a new player can see where things are, then folds away by itself.
 */
export function DockPanel({
  icon, label, badge, dot, attention = false, children, className = "", align = "left", up = false, hint = true, anchor = "self", onOpenChange,
}: {
  icon: ReactNode; label: string;
  /** a small number or word on the handle ("1" buddy here) */
  badge?: string | number | null;
  /** a coloured dot on the handle: true is green, false is grey, undefined is none */
  dot?: boolean;
  /** something new needs a look (an invitation arrived): the handle pulses, and the panel opens briefly each time this turns on */
  attention?: boolean;
  children: ReactNode;
  /** where the handle sits on the screen: absolute position classes */
  className?: string;
  align?: "left" | "right";
  /** the panel opens above the handle (for things along the bottom edge) */
  up?: boolean;
  hint?: boolean;
  /** where the panel hangs from: its own handle, or the nearest positioned parent (for a row of handles, so the panels stay on screen) */
  anchor?: "self" | "parent";
  onOpenChange?: (open: boolean) => void;
}) {
  const [sticky, setSticky] = useState(false); // opened by a click or tap: stays until closed
  const [peek, setPeek] = useState(false); // opened by the pointer being over it, or the first-look hint
  const [focused, setFocused] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const open = sticky || peek || focused;
  const id = useId();

  const later = useCallback((fn: () => void, ms: number) => { if (timer.current) clearTimeout(timer.current); timer.current = setTimeout(fn, ms); }, []);
  const stop = useCallback(() => { if (timer.current) { clearTimeout(timer.current); timer.current = null; } }, []);

  // the first-look hint
  useEffect(() => {
    if (!hint) return;
    const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const a = setTimeout(() => setPeek(true), 400), b = setTimeout(() => setPeek(false), 3600);
    return () => { clearTimeout(a); clearTimeout(b); };
  }, [hint]);
  useEffect(() => {
    if (!attention) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const a = setTimeout(() => setPeek(true), 0), b = setTimeout(() => setPeek(false), 4500);
    return () => { clearTimeout(a); clearTimeout(b); };
  }, [attention]);
  useEffect(() => () => stop(), [stop]);
  useEffect(() => { onOpenChange?.(open); }, [open, onOpenChange]);

  // only one panel is open at a time: opening this one folds the others away
  useEffect(() => {
    const other = (e: Event) => { if ((e as CustomEvent<string>).detail !== id) { setSticky(false); setPeek(false); setFocused(false); } };
    window.addEventListener("dock-open", other);
    return () => window.removeEventListener("dock-open", other);
  }, [id]);
  useEffect(() => { if (open) window.dispatchEvent(new CustomEvent("dock-open", { detail: id })); }, [open, id]);

  // a tap or click elsewhere, or Escape, folds it away
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) { setSticky(false); setPeek(false); } };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setSticky(false); setPeek(false); setFocused(false); (document.activeElement as HTMLElement | null)?.blur?.(); } };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  const hover = (e: React.PointerEvent) => { if (e.pointerType === "touch") return; stop(); setPeek(true); };
  const leave = (e: React.PointerEvent) => { if (e.pointerType === "touch") return; later(() => setPeek(false), 650); };

  return (
    <div ref={box} className={`z-20 ${open ? "z-30" : ""} ${className}`} onPointerEnter={hover} onPointerLeave={leave}
      onFocus={() => setFocused(true)} onBlur={(e) => { if (!box.current?.contains(e.relatedTarget as Node)) setFocused(false); }}>
      <div className={`${anchor === "self" ? "relative" : ""} flex ${align === "right" ? "justify-end" : "justify-start"}`}>
        <button type="button" aria-expanded={open} aria-controls={id} onClick={() => { stop(); setSticky((s) => !s); setPeek(false); }}
          className={`flex min-h-10 items-center gap-2 rounded-full px-3.5 py-1.5 text-sm font-bold shadow-lg ring-1 ring-black/10 backdrop-blur transition-colors ${open ? "bg-[#1e1a28] text-white" : attention ? "bg-[#f6c63a] text-[#3a2412] motion-safe:animate-pulse" : "bg-white/90 text-[#1e1a28] hover:bg-white"}`}>
          <span aria-hidden className="text-lg leading-none">{icon}</span>
          <span>{label}</span>
          {dot !== undefined && <span aria-hidden className={`h-2.5 w-2.5 rounded-full ring-2 ring-white/70 ${dot ? "bg-[#2fbf71]" : "bg-[#9a96a6]"}`} />}
          {badge !== undefined && badge !== null && badge !== 0 && badge !== "" && <span className="grid h-5 min-w-5 place-items-center rounded-full bg-[#f2622a] px-1 text-[11px] font-extrabold text-white">{badge}</span>}
          <span aria-hidden className={`text-[10px] opacity-60 transition-transform motion-reduce:transition-none ${open ? (up ? "" : "rotate-180") : up ? "rotate-180" : ""}`}>{"▾"}</span>
        </button>
        <section id={id} role="region" aria-label={label} hidden={!open}
          className={`absolute ${up ? "bottom-full mb-1.5" : "top-full mt-1.5"} ${align === "right" ? "right-0" : "left-0"} max-h-[min(60vh,28rem)] w-[min(18.5rem,calc(100vw-1.5rem))] overflow-y-auto rounded-2xl bg-[#1e1a28]/95 p-3 text-white shadow-2xl ring-1 ring-white/10 backdrop-blur motion-safe:animate-[dock-in_140ms_ease-out]`}>
          {children}
        </section>
      </div>
    </div>
  );
}

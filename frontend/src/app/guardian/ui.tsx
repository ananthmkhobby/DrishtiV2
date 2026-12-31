"use client";
import { useEffect, useId } from "react";
import { createPortal } from "react-dom";

/** Small set of line icons (24px grid), so the parent area needs no icon package. */
const PATHS: Record<string, string> = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  book: "M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5zM4 5.5V21M8 7h8M8 11h6",
  tasks: "M9 4h6v3H9zM7 5.5H6a1 1 0 0 0-1 1V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6.5a1 1 0 0 0-1-1h-1M9 14l2 2 4-4",
  users: "M16 20v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 18.5V20M10 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM20 20v-1.5a3.5 3.5 0 0 0-2.5-3.35M15.5 4.2a3.5 3.5 0 0 1 0 6.6",
  tablet: "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zM11 18h2",
  camera: "M4 8h3l1.5-2h7L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1zM12 17a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z",
  plus: "M12 5v14M5 12h14",
  check: "m5 12.5 4.5 4.5L19 7.5",
  x: "M6 6l12 12M18 6 6 18",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  spark: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z",
  out: "M9 20H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h4M16 16l4-4-4-4M20 12H9",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  eye: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  shield: "M12 3 5 6v5c0 4.5 3 8.2 7 10 4-1.8 7-5.5 7-10V6z",
  file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h4",
};

export function Icon({ name, className = "size-5" }: { name: keyof typeof PATHS | string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d={PATHS[name] ?? PATHS.spark} />
    </svg>
  );
}

type Tone = "neutral" | "good" | "check" | "wrong" | "brand";
const TONES: Record<Tone, string> = {
  neutral: "bg-paper text-muted ring-line",
  good: "bg-good-bg text-good ring-good/15",
  check: "bg-check-bg text-check ring-check/20",
  wrong: "bg-wrong-bg text-wrong ring-wrong/15",
  brand: "bg-[#eceafd] text-blue ring-blue/15",
};

export function Badge({ tone = "neutral", children, dot }: { tone?: Tone; children: React.ReactNode; dot?: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${TONES[tone]}`}>
      {dot && <span className="size-1.5 rounded-full bg-current" aria-hidden />}
      {children}
    </span>
  );
}

const BTN = {
  primary: "bg-blue text-white shadow-[0_1px_2px_rgba(67,56,202,0.4),inset_0_1px_0_rgba(255,255,255,0.15)] hover:bg-[#3a30b3] active:bg-[#322aa0]",
  dark: "bg-ink text-white hover:bg-[#1c2745] active:bg-[#0a1020]",
  soft: "bg-white text-ink ring-1 ring-line hover:bg-paper active:bg-[#eceef5]",
  ghost: "text-muted hover:bg-paper hover:text-ink",
  danger: "bg-wrong-bg text-wrong hover:brightness-95",
} as const;

export function Button({ variant = "primary", size = "md", icon, children, className = "", ...rest }:
  React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof BTN; size?: "sm" | "md" | "lg"; icon?: string }) {
  const sz = size === "sm" ? "h-9 px-3 text-sm" : size === "lg" ? "h-12 px-6 text-base" : "h-11 px-4 text-[15px]";
  return (
    <button {...rest} className={`inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl font-semibold transition disabled:cursor-not-allowed disabled:opacity-45 ${sz} ${BTN[variant]} ${className}`}>
      {icon && <Icon name={icon} className="size-[18px]" />}{children}
    </button>
  );
}

export const inputCls = "h-11 w-full rounded-xl border border-line bg-white px-3.5 text-[15px] text-ink shadow-[inset_0_1px_2px_rgba(16,24,40,0.03)] outline-none transition placeholder:text-[#98a2b3] focus:border-blue focus:ring-4 focus:ring-blue/10";

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-semibold text-ink">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted">{hint}</span>}
    </label>
  );
}

export function Segmented<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { id: T; label: string; count?: number }[]; label: string }) {
  return (
    <div role="tablist" aria-label={label} className="inline-flex max-w-full gap-1 overflow-x-auto rounded-xl bg-[#eceef5] p-1">
      {options.map((o) => (
        <button key={o.id} role="tab" aria-selected={value === o.id} onClick={() => onChange(o.id)}
          className={`flex shrink-0 items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-semibold transition ${value === o.id ? "bg-white text-ink shadow-sm" : "text-muted hover:text-ink"}`}>
          {o.label}{o.count !== undefined && <span className="rounded-full bg-paper px-1.5 text-xs text-muted">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function PageHeader({ title, sub, action }: { title: string; sub?: string; action?: React.ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4 pb-6">
      <div>
        <h1 className="text-[28px] leading-tight font-semibold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-[15px] text-muted">{sub}</p>}
      </div>
      {action}
    </header>
  );
}

export function SectionTitle({ title, sub, action }: { title: string; sub?: string; action?: React.ReactNode }) {
  return (
    <div className="mb-3 flex items-end justify-between gap-3">
      <div>
        <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
        {sub && <p className="text-sm text-muted">{sub}</p>}
      </div>
      {action}
    </div>
  );
}

export function Empty({ icon, title, body, action }: { icon: string; title: string; body: string; action?: React.ReactNode }) {
  return (
    <div className="pro-card flex flex-col items-center gap-3 px-6 py-12 text-center">
      <span className="grid size-12 place-items-center rounded-2xl bg-[#eceafd] text-blue"><Icon name={icon} className="size-6" /></span>
      <p className="text-base font-semibold">{title}</p>
      <p className="max-w-sm text-sm text-muted">{body}</p>
      {action}
    </div>
  );
}

export function Skeleton({ className = "h-24" }: { className?: string }) {
  return <div className={`pro-skeleton ${className}`} aria-hidden />;
}

export function Progressbar({ value, tone = "brand" }: { value: number; tone?: "brand" | "good" }) {
  return (
    <div className="h-1.5 overflow-hidden rounded-full bg-[#eceef5]" role="progressbar" aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <div className={`h-full rounded-full transition-all duration-500 ${tone === "good" ? "bg-good" : "bg-blue"}`} style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
    </div>
  );
}

/** A slide-over panel (bottom-aligned full width on phones). Escape or a click outside closes it. */
export function Sheet({ title, sub, onClose, children }: { title: string; sub?: string; onClose: () => void; children: React.ReactNode }) {
  const id = useId();
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", k); document.body.style.overflow = prev; };
  }, [onClose]);
  // Rendered at the top of the parent area (still inside .pro, so it keeps the theme): a panel opened from within a page
  // would otherwise be clipped by that page's slide-in animation, which makes `fixed` relative to the page.
  const root = typeof document === "undefined" ? null : (document.querySelector(".pro") ?? document.body);
  if (!root) return null;
  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end bg-[#0f1729]/40 backdrop-blur-[2px]" onClick={onClose}>
      <aside role="dialog" aria-modal="true" aria-labelledby={id} onClick={(e) => e.stopPropagation()}
        className="pro-sheet mt-12 flex h-[calc(100%-3rem)] w-full flex-col self-end overflow-hidden rounded-t-3xl bg-paper shadow-2xl sm:mt-0 sm:h-full sm:max-w-xl sm:self-stretch sm:rounded-none sm:rounded-l-3xl">
        <header className="flex items-start justify-between gap-3 border-b border-line bg-white px-6 py-5">
          <div>
            <h2 id={id} className="text-xl font-semibold tracking-tight">{title}</h2>
            {sub && <p className="text-sm text-muted">{sub}</p>}
          </div>
          <button onClick={onClose} aria-label="Close" className="grid size-9 place-items-center rounded-full text-muted hover:bg-paper hover:text-ink"><Icon name="x" /></button>
        </header>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-6">{children}</div>
      </aside>
    </div>,
    root,
  );
}

export function Toast({ message, tone = "good", onClose }: { message: string; tone?: "good" | "wrong"; onClose: () => void }) {
  useEffect(() => {
    const t = setTimeout(onClose, 6500);
    return () => clearTimeout(t);
  }, [message, onClose]);
  return (
    <div role="status" aria-live="polite" className="pro-in fixed inset-x-4 bottom-24 z-[60] mx-auto flex max-w-md items-start gap-3 rounded-2xl bg-ink px-4 py-3.5 text-[15px] text-white shadow-2xl lg:bottom-8">
      <span className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full ${tone === "good" ? "bg-good" : "bg-wrong"}`}><Icon name={tone === "good" ? "check" : "x"} className="size-3.5" /></span>
      <p className="flex-1">{message}</p>
      <button onClick={onClose} aria-label="Dismiss" className="text-white/60 hover:text-white"><Icon name="x" className="size-4" /></button>
    </div>
  );
}

export function dueInfo(due: string | null): { label: string; tone: Tone } | null {
  if (!due) return null;
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const d = new Date(`${due}T00:00:00`);
  const days = Math.round((d.getTime() - today.getTime()) / 86400000);
  if (days < 0) return { label: `Overdue · ${-days}d`, tone: "wrong" };
  if (days === 0) return { label: "Due today", tone: "check" };
  if (days === 1) return { label: "Due tomorrow", tone: "check" };
  if (days < 7) return { label: `Due in ${days} days`, tone: "neutral" };
  return { label: `Due ${d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}`, tone: "neutral" };
}

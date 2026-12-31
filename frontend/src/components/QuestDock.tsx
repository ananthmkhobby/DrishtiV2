"use client";
import { DockPanel } from "@/components/DockPanel";
import type { QuestState } from "@/lib/api";

/** Today's Street Quest and the stamp book, folded into one small handle. It pulses (and opens once) while there is a new mystery to start. */
export function QuestDock({ quest: q, busy, deliveryUnderway, canStart, onStart, onVisit }: { quest: QuestState; busy: boolean; deliveryUnderway: boolean; canStart: boolean; onStart: () => void; onVisit: (i: number) => void }) {
  const going = q.status === "offered" || q.status === "active";
  const full = q.stamps % q.per_landmark;
  return (
    <DockPanel align="right" anchor="parent" hint={false} attention={q.status === "available" && !busy} icon={"\u{1F50E}"} label="Quest" badge={q.stamps > 0 ? `\u{1F3C5}${q.stamps}` : null}>
      <div className="space-y-3">
        <p className="text-xs font-extrabold tracking-[0.2em] text-[#f6c63a]">TODAY&apos;S STREET QUEST</p>
        {q.status === "done" && q.done ? (
          <div className="space-y-1.5">
            <p className="text-lg leading-tight font-extrabold">{q.done.emoji} {q.done.title}</p>
            <p className="text-sm leading-snug">{q.done.outro}</p>
            {q.page && <p className="text-sm">{"\u{1F4C4}"} About your page: <b>{q.page.topic || q.page.title}</b></p>}
            <p className="rounded-xl bg-white/10 px-3 py-2 text-sm font-semibold">{"\u{1F3C5}"} Stamp earned. A new mystery comes tomorrow.</p>
          </div>
        ) : going ? (
          <p className="text-sm leading-snug">{q.page ? `\u{1F4C4} About your page: ${q.page.topic || q.page.title}. ` : ""}{q.status === "offered" ? "Your mystery is waiting. Accept it to begin." : "Your mystery is under way. Follow the arrow to the next clue."}</p>
        ) : (
          <div className="space-y-2">
            {q.page ? (
              <p className="rounded-xl bg-white/10 px-3 py-2 text-sm leading-snug">{"\u{1F4C4}"} You scanned <b>{q.page.title}</b>. Today&apos;s mystery will ask about it: four clues from your page.</p>
            ) : (
              <p className="text-sm leading-snug">A new mystery on the street today. Four places, four clues, and a stamp when you solve it.</p>
            )}
            <button onClick={onStart} disabled={busy || !canStart} className="min-h-12 w-full rounded-xl bg-[#f6c63a] px-3 text-sm font-extrabold text-[#3a2412] disabled:opacity-50">
              {deliveryUnderway ? "Finish your delivery first" : busy ? "Finding the mystery…" : `\u{1F50E} Start today's mystery`}
            </button>
          </div>
        )}
        <div>
          <p className="mb-1 text-xs font-bold tracking-wider opacity-70">STAMP BOOK</p>
          <div className="flex flex-wrap gap-1.5" role="img" aria-label={`${q.stamps} ${q.stamps === 1 ? "stamp" : "stamps"}`}>
            {Array.from({ length: q.per_landmark }, (_, i) => {
              const filled = q.next === null ? q.stamps > 0 : i < full;
              return <span key={i} aria-hidden className={`grid h-8 w-8 place-items-center rounded-full text-sm font-bold ${filled ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/10 text-white/50 ring-1 ring-white/20"}`}>{filled ? "★" : i + 1}</span>;
            })}
          </div>
          {q.next && <p className="mt-1.5 text-sm">{q.next.emoji} <b>{q.next.need}</b> more {q.next.need === 1 ? "stamp" : "stamps"} to open <b>{q.next.name}</b></p>}
        </div>
        {q.landmarks.length > 0 && (
          <ul className="space-y-1 text-sm">
            {q.landmarks.map((l, i) => (
              <li key={l.name} className="flex items-center gap-2 rounded-lg bg-white/10 px-2.5 py-1.5">
                <span className="min-w-0 flex-1"><span aria-hidden>{l.emoji}</span> <b>{l.name}</b><span className="block text-xs opacity-80">{l.line}</span></span>
                <button onClick={() => onVisit(i)} aria-label={`Show me ${l.name}`} className="min-h-11 shrink-0 rounded-lg bg-[#f6c63a] px-2.5 text-xs font-extrabold text-[#3a2412]">Show me</button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </DockPanel>
  );
}

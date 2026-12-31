"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { answerOrder, ApiError, getFare, hintOrder, shownOrder, skipOrder, type FareKind, type MarketOrder } from "@/lib/api";

type Outcome = { kind: "served" | "learned"; message: string; answer?: string; explain?: string | null };

const TITLE: Record<FareKind, { emoji: string; name: string; go: string }> = {
  metro: { emoji: "\u{1F687}", name: "Namma Metro ticket counter", go: "Board the metro" },
  auto: { emoji: "\u{1F6FA}", name: "Auto stand", go: "Hop in" },
};

/**
 * A fare question before a ride: "Your ticket to Lake Road costs ₹15. You pay with ₹20. How much change?" It is an ordinary Market Day
 * order, so it has the same help: a hint is always there, three wrong tries show the way through, and it can be skipped. The ride never
 * depends on the answer. If the question cannot be fetched (offline, or today's are used up) the ride simply starts.
 * Nothing real is charged, and no score is shown.
 */
export function FareCard({ childId, kind, to, onGo, onCancel }: { childId: string; kind: FareKind; to: string; onGo: () => void; onCancel: () => void }) {
  const [order, setOrder] = useState<MarketOrder | null>(null);
  const [entry, setEntry] = useState("");
  const [hint, setHint] = useState<string | null>(null);
  const [nudge, setNudge] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const went = useRef(false);
  const goRef = useRef(onGo);
  useEffect(() => { goRef.current = onGo; });
  const go = useCallback(() => { if (!went.current) { went.current = true; goRef.current(); } }, []); // once, whichever way the card ends

  useEffect(() => {
    let live = true;
    getFare(childId, kind, to)
      .then((f) => { if (!live) return; if (!f.order) go(); else { setOrder(f.order); void shownOrder(childId, f.order.id).catch(() => { /* only the timing is lost */ }); } })
      .catch(() => { if (live) go(); }); // never a barrier: if the question cannot be had, the ride goes ahead
    return () => { live = false; };
  }, [childId, kind, to, go]);

  const fail = (e: unknown) => setError(e instanceof ApiError ? e.message : "Can't reach the counter. You can skip and ride.");

  const serve = useCallback(async () => {
    if (!order || !entry || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const a = await answerOrder(childId, order.id, entry);
      if (a.done) setOutcome({ kind: a.correct ? "served" : "learned", message: a.message, answer: a.answer, explain: a.explain });
      else { setNudge(a.hint ?? a.message); setHint(a.hint ?? null); setEntry(""); }
    } catch (e) { fail(e); } finally { setBusy(false); }
  }, [order, entry, busy, outcome, childId]);

  async function help() {
    if (!order || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const h = await hintOrder(childId, order.id);
      if (h.done) setOutcome({ kind: "learned", message: h.message ?? "Here is how it goes.", answer: h.answer, explain: h.explain }); else setHint(h.hint ?? null);
    } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function skip() {
    if (!order || busy) return;
    if (outcome) { go(); return; }
    setBusy(true);
    try { await skipOrder(childId, order.id); } catch { /* the ride goes ahead either way */ } finally { setBusy(false); }
    go();
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); if (order && !outcome) void skip(); else onCancel(); return; }
      if (outcome) { if (e.key === "Enter") go(); return; }
      if (!order) return;
      if (/^\d$/.test(e.key)) setEntry((v) => (v.length < 9 ? v + e.key : v));
      else if (e.key === "Backspace") setEntry((v) => v.slice(0, -1));
      else if (e.key === "Enter") void serve();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const t = TITLE[kind];
  const shownHint = hint ?? order?.hint ?? null;
  return (
    <div className="absolute inset-0 z-30 flex items-end justify-center bg-[#1e1a28]/70 sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-label={`${t.name}: fare question`}>
      <div className="max-h-[94dvh] w-full max-w-md space-y-3 overflow-y-auto rounded-t-3xl bg-card p-4 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl sm:rounded-3xl sm:p-5">
        <div className="flex items-center gap-3">
          <span className="text-4xl" aria-hidden>{t.emoji}</span>
          <div>
            <p className="text-xs font-bold tracking-[0.2em] text-[#5b2a86]">{t.name.toUpperCase()}</p>
            <p className="text-sm text-muted">Going to {to}. Pretend money: nothing is really charged.</p>
          </div>
        </div>

        {!order && <p className="py-6 text-center text-lg text-muted motion-safe:animate-pulse">Getting your fare…</p>}

        {order && !outcome && (
          <>
            <p className="rounded-2xl bg-paper p-4 text-xl leading-snug sm:text-xl">{order.text}</p>
            {(shownHint || nudge) && <p role="status" className="rounded-xl bg-[#fff3cf] p-3 text-lg text-[#6b4a00]">{shownHint ?? nudge}</p>}
            <div className="flex h-16 items-center justify-center rounded-2xl bg-white text-4xl font-bold tracking-wider ring-2 ring-line" aria-live="polite" aria-label={entry ? `Your answer ${entry}` : "Type your answer"}>
              {order.unit === "₹" && <span className="mr-1 text-muted">₹</span>}
              <span>{entry || <span className="text-muted/50">?</span>}</span>
            </div>
            <div className="grid grid-cols-3 gap-2" role="group" aria-label="Number pad">
              {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
                <button key={d} onClick={() => setEntry((v) => (v.length < 9 ? v + d : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40 sm:h-14">{d}</button>
              ))}
              <button onClick={() => setEntry((v) => v.slice(0, -1))} aria-label="Delete" className="h-14 rounded-2xl bg-paper text-2xl ring-1 ring-line">⌫</button>
              <button onClick={() => setEntry((v) => (v.length < 9 ? v + "0" : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40 sm:h-14">0</button>
              <button onClick={() => void serve()} disabled={!entry || busy} className="h-14 rounded-2xl bg-[#7b3fa0] text-lg font-extrabold text-white disabled:opacity-40">{busy ? "…" : "Pay"}</button>
            </div>
            <div className="flex gap-2">
              <button onClick={() => void help()} disabled={busy} className="h-12 flex-1 rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">{shownHint ? "Another hint" : "Give me a hint"}</button>
              <button onClick={() => void skip()} disabled={busy} className="h-12 rounded-2xl bg-[#f3ecf9] px-4 font-bold text-[#5b2a86] disabled:opacity-50">Skip and ride</button>
            </div>
          </>
        )}

        {order && outcome && (
          <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
            <p className="text-5xl motion-safe:animate-bounce" aria-hidden>{outcome.kind === "served" ? "🎉" : "💡"}</p>
            <h2 className="text-2xl font-semibold">{outcome.message}</h2>
            {outcome.answer && <p className="text-lg">The answer is <b className="text-2xl">{order.unit === "₹" ? "₹" : ""}{Number(outcome.answer).toLocaleString("en-IN")}</b>.</p>}
            {outcome.explain && <p className="rounded-xl bg-white p-3 text-left text-lg ring-1 ring-line">{outcome.explain}</p>}
            <button onClick={go} autoFocus className="h-14 w-full rounded-2xl bg-[#7b3fa0] text-xl font-semibold text-white">{t.go}</button>
          </div>
        )}

        {error && <p role="alert" className="rounded-xl bg-check-bg p-3 text-check">{error}</p>}
        {!order && <button onClick={onCancel} className="w-full rounded-2xl py-2 font-semibold text-muted underline">Not now</button>}
      </div>
    </div>
  );
}

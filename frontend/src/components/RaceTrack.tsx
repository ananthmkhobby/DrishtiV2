"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  answerOrder, ApiError, cancelRace, getRace, hintOrder, joinRace, shownOrder, skipOrder, startRace,
  type RaceState,
} from "@/lib/api";
import type { SignalInfo } from "@/lib/neighbourhood3d";

type Outcome = { kind: "served" | "learned"; message: string; answer?: string; explain?: string | null };

const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

/**
 * Buddy Race: two buddies drive one car. Each checkpoint asks each of them their own question, at their own level (the same customers as
 * Market Day). The car moves on when BOTH have finished theirs, so whoever is ahead waits and cheers their buddy on with a fixed signal.
 * There is no loser: if the clock runs out it says how far the car got. A child sees how many checkpoints each of them has finished, never
 * a name, a score, or whether their buddy got it right.
 */
export function RaceTrack({ childId, buddyId, onClose, signals, onSignal, signalCooling, heard }: {
  childId: string; buddyId: string | null; onClose: () => void;
  signals: SignalInfo[]; onSignal: (code: string, emoji: string) => void; signalCooling: boolean; heard: { nick: string; emoji: string; label: string } | null;
}) {
  const [r, setR] = useState<RaceState | null>(null);
  const [wrongPicks, setWrongPicks] = useState<number[]>([]);
  const [entry, setEntry] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [nudge, setNudge] = useState("");
  const [hint, setHint] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [deadline, setDeadline] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const mounted = useRef(true);
  const outcomeRef = useRef<Outcome | null>(null);
  useEffect(() => { outcomeRef.current = outcome; }, [outcome]);

  const fail = useCallback((e: unknown) => { if (mounted.current) setError(e instanceof ApiError ? e.message : "Can't reach the race track. Try again in a moment."); }, []);
  const apply = useCallback((s: RaceState) => {
    // an order being finished stays on screen until "Next": a new question must not replace the explanation under the child's eyes
    setR((prev) => (outcomeRef.current && prev && s.status === "running" ? { ...s, order: prev.order } : s));
    setDeadline(Date.now() + (s.ends_in ?? 0) * 1000);
  }, []);
  const look = useCallback(async () => {
    try { const s = await getRace(childId); if (mounted.current) apply(s); } catch (e) { fail(e); }
  }, [childId, apply, fail]);
  useEffect(() => { mounted.current = true; void look(); return () => { mounted.current = false; }; }, [look]);
  // a race is shared, so look at it every couple of seconds: the buddy's progress, the clock, whether the car moved
  useEffect(() => { const t = setInterval(() => void look(), 2000); return () => clearInterval(t); }, [look]);
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(t); }, []);

  const order = r?.status === "running" ? r.order ?? null : null;
  const orderId = order?.id;
  const shownFor = useRef<string | null>(null);
  useEffect(() => {
    if (!orderId || outcome || shownFor.current === orderId) return;
    shownFor.current = orderId;
    void shownOrder(childId, orderId).catch(() => { /* only the timing for this one is lost */ });
  }, [orderId, outcome, childId]);
  // a new customer: clear what the last one left behind
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the entry and hints belong to one customer, so they reset when the customer changes
  useEffect(() => { setEntry(""); setNudge(""); setHint(null); setWrongPicks([]); }, [orderId]);

  const serve = useCallback(async (picked?: string) => {
    const text = picked ?? entry;
    if (!order || !text || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const a = await answerOrder(childId, order.id, text);
      if (a.done) { setOutcome({ kind: a.correct ? "served" : "learned", message: a.message, answer: a.answer, explain: a.explain }); void look(); }
      else { setNudge(a.hint ?? a.message); setHint(a.hint ?? null); setEntry(""); if (picked !== undefined) setWrongPicks((w) => [...w, Number(picked)]); }
    } catch (e) { fail(e); } finally { setBusy(false); }
  }, [order, entry, busy, outcome, childId, look, fail]);

  async function help() {
    if (!order || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const h = await hintOrder(childId, order.id);
      if (h.done) { setOutcome({ kind: "learned", message: h.message ?? "Here is how it goes.", answer: h.answer, explain: h.explain }); void look(); } else setHint(h.hint ?? null);
    } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function skip() {
    if (!order || busy || outcome) return;
    setBusy(true);
    try { await skipOrder(childId, order.id); setOutcome(null); await look(); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function act(fn: () => Promise<RaceState>) {
    setBusy(true); setError("");
    try { const s = await fn(); setOutcome(null); apply(s); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  const next = () => { setOutcome(null); void look(); };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") return onClose();
      if (outcome) { if (e.key === "Enter") next(); return; }
      if (!order || order.options) return;
      if (/^\d$/.test(e.key)) setEntry((v) => (v.length < 9 ? v + e.key : v));
      else if (e.key === "Backspace") setEntry((v) => v.slice(0, -1));
      else if (e.key === "Enter") void serve();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const total = r?.checkpoints ?? 6;
  const progress = r?.progress ?? 0;
  const left = r?.status === "running" ? Math.max(0, Math.ceil((deadline - now) / 1000)) : 0;
  const buddy = r?.buddy?.nickname ?? "your buddy";

  return (
    <div className="absolute inset-0 z-20 grid place-items-center bg-[#1e1a28]/75 p-2 sm:p-4" role="dialog" aria-label="Buddy Race">
      <div className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-3xl bg-card shadow-2xl">
        <header className="flex items-center gap-3 border-b border-line bg-[#7a4e0a] px-4 py-3 text-white">
          <span className="text-3xl" aria-hidden>🏁</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xl leading-tight font-extrabold">Buddy Race</p>
            <p className="truncate text-sm font-semibold opacity-80">{r?.buddy ? `You and ${buddy} drive one car` : "Two buddies, one car"}</p>
          </div>
          <button onClick={onClose} className="shrink-0 rounded-xl bg-white/80 px-3 py-2 text-sm font-bold text-[#1e1a28]">Back to the street</button>
        </header>

        {error && <p role="alert" className="m-3 rounded-xl bg-check-bg px-4 py-3 text-center text-check">{error}</p>}
        {!r && !error && <p className="p-10 text-center text-xl text-muted">Getting the car ready…</p>}

        {r && (
          <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
            {(r.status === "running" || r.status === "finished" || r.status === "timeup") && (
              <div className="rounded-2xl bg-[#2b2540] px-4 py-3 text-white">
                {r.status === "running" && <p className="text-2xl font-extrabold tabular-nums" aria-label={`${left} seconds left`}>⏱ {clock(left)}</p>}
                <div className="relative mx-8 mt-2 h-14" role="progressbar" aria-label="The car's progress" aria-valuemin={0} aria-valuemax={total} aria-valuenow={progress}>
                  <div className="absolute inset-x-0 top-1/2 h-2 -translate-y-1/2 rounded-full bg-white/25" />
                  {Array.from({ length: total + 1 }, (_, i) => (
                    <span key={i} className={`absolute top-1/2 h-5 w-1 -translate-x-1/2 -translate-y-1/2 rounded ${i <= progress ? "bg-[#f6c63a]" : "bg-white/40"}`} style={{ left: `${(i / total) * 100}%` }} aria-hidden />
                  ))}
                  <span className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 text-4xl transition-all duration-700 motion-reduce:transition-none" style={{ left: `${(Math.min(progress, total) / total) * 100}%` }} aria-hidden>🏎️</span>
                  <span className="absolute -right-8 top-1/2 -translate-y-1/2 text-3xl" aria-hidden>🏁</span>
                </div>
                <p className="mt-1 text-sm font-semibold tabular-nums">Checkpoint {Math.min(progress, total)} of {total}{r.car ? ` · ${r.car.name}` : ""}</p>
                {r.status === "running" && (
                  <p className="text-sm opacity-80" aria-live="polite">You: {r.you?.done ?? 0} of {total} · {buddy}: {r.buddy_done ?? 0} of {total}. The car moves when you have both finished.</p>
                )}
              </div>
            )}

            {r.status === "none" && !outcome && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl" aria-hidden>🏎️</p>
                <h2 className="text-2xl font-semibold">{buddyId ? "Race with your buddy" : "No race right now"}</h2>
                <p className="text-lg text-muted">{buddyId ? `${total} checkpoints, about 4 minutes. At each one you and your buddy each get your own question. The car moves when you have both answered, so cheer each other on!` : "Open a race from the street when your buddy is here."}</p>
                {buddyId && <button onClick={() => void act(() => startRace(childId, buddyId))} disabled={busy} className="h-14 w-full rounded-2xl bg-[#f6a21e] text-xl font-extrabold text-[#3a2412] disabled:opacity-50">{busy ? "…" : "Ask them to race"}</button>}
              </div>
            )}

            {r.status === "lobby" && r.role === "starter" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-5xl motion-safe:animate-pulse" aria-hidden>⏳</p>
                <h2 className="text-2xl font-semibold">Waiting for {buddy}…</h2>
                <p className="text-lg text-muted">They will see your invitation on the street. It waits for about {Math.ceil((r.lobby_ends_in ?? 0) / 60)} {Math.ceil((r.lobby_ends_in ?? 0) / 60) === 1 ? "minute" : "minutes"}.</p>
                <button onClick={() => void act(() => cancelRace(childId))} disabled={busy} className="h-12 w-full rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">Never mind</button>
              </div>
            )}
            {r.status === "lobby" && r.role === "guest" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl" aria-hidden>🏎️</p>
                <h2 className="text-2xl font-semibold">{buddy} wants to race!</h2>
                <p className="text-lg text-muted">{total} checkpoints, about 4 minutes. You each get your own questions, and the car moves when you have both answered.</p>
                <button onClick={() => void act(() => joinRace(childId))} disabled={busy} className="h-14 w-full rounded-2xl bg-[#f6a21e] text-xl font-extrabold text-[#3a2412] disabled:opacity-50">{busy ? "…" : "Let's go!"}</button>
                <button onClick={() => void act(() => cancelRace(childId))} disabled={busy} className="h-12 w-full rounded-2xl font-semibold text-muted underline disabled:opacity-50">Not now</button>
              </div>
            )}

            {order && !outcome && (
              <>
                <div className="flex items-start gap-3">
                  <span className="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-paper text-3xl ring-1 ring-line" aria-hidden>{order.customer.emoji}</span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-bold tracking-wide text-muted uppercase">{order.customer.name} says</p>
                    <p className="rounded-2xl rounded-tl-sm bg-paper px-4 py-3 text-xl leading-snug ring-1 ring-line">{order.text}</p>
                  </div>
                </div>
                {(hint || order.hint || nudge) && <p role="status" className="rounded-2xl bg-[#e9efff] px-4 py-3 text-lg text-[#1f3a7a]"><span aria-hidden>💡 </span>{hint ?? order.hint ?? nudge}</p>}
                {order.options ? (
                  <div className="grid gap-2" role="group" aria-label="Choices">
                    {order.options.map((o, i) => (
                      <button key={i} onClick={() => void serve(String(i))} disabled={busy || wrongPicks.includes(i)}
                        className={`min-h-14 rounded-2xl px-4 py-3 text-left text-lg font-semibold ring-1 ring-line disabled:opacity-40 ${wrongPicks.includes(i) ? "bg-paper line-through" : "bg-paper active:bg-[#f6c63a]/40"}`}>
                        <span className="mr-2 inline-grid h-7 w-7 place-items-center rounded-full bg-white text-sm ring-1 ring-line" aria-hidden>{String.fromCharCode(65 + i)}</span>{o}
                      </button>
                    ))}
                  </div>
                ) : (
                  <>
                    <div className="flex h-16 items-center justify-center rounded-2xl bg-white text-4xl font-bold tracking-wider ring-2 ring-line" aria-live="polite" aria-label={entry ? `Your answer ${entry}` : "Type your answer"}>
                      {order.unit === "₹" && <span className="mr-1 text-muted">₹</span>}
                      <span>{entry || <span className="text-muted/50">?</span>}</span>
                      {order.unit === "cm" && <span className="ml-2 text-2xl text-muted">cm</span>}
                    </div>
                    <div className="grid grid-cols-3 gap-2" role="group" aria-label="Number pad">
                      {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
                        <button key={d} onClick={() => setEntry((v) => (v.length < 9 ? v + d : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40">{d}</button>
                      ))}
                      <button onClick={() => setEntry((v) => v.slice(0, -1))} aria-label="Delete" className="h-14 rounded-2xl bg-paper text-2xl ring-1 ring-line">⌫</button>
                      <button onClick={() => setEntry((v) => (v.length < 9 ? v + "0" : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40">0</button>
                      <button onClick={() => void serve()} disabled={!entry || busy} className="h-14 rounded-2xl bg-[#f6a21e] text-lg font-extrabold text-[#3a2412] disabled:opacity-40">{busy ? "…" : "Drive!"}</button>
                    </div>
                  </>
                )}
                <div className="flex gap-2">
                  <button onClick={() => void help()} disabled={busy} className="h-12 flex-1 rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">{hint || order.hint ? "Another hint" : "Give me a hint"}</button>
                  <button onClick={() => void skip()} disabled={busy} className="h-12 rounded-2xl px-4 font-semibold text-muted underline disabled:opacity-50">Skip this one</button>
                </div>
              </>
            )}

            {outcome && r.status === "running" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl motion-safe:animate-bounce" aria-hidden>{outcome.kind === "served" ? "🎉" : "💡"}</p>
                <h2 className="text-2xl font-semibold">{outcome.message}</h2>
                {outcome.answer && (order?.options
                  ? <p className="text-lg">The answer is <b className="text-xl">{order.options[Number(outcome.answer)]}</b></p>
                  : <p className="text-lg">The answer is <b className="text-2xl">{order?.unit === "₹" ? "₹" : ""}{Number(outcome.answer).toLocaleString("en-IN")}{order?.unit === "cm" ? " cm" : ""}</b>.</p>)}
                {outcome.explain && <p className="rounded-xl bg-white p-3 text-left text-lg ring-1 ring-line">{outcome.explain}</p>}
                <button onClick={next} autoFocus className="h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white">Next</button>
              </div>
            )}

            {r.status === "running" && !order && !outcome && (
              <div className="space-y-2 rounded-2xl bg-paper p-5 text-center">
                <p className="text-5xl motion-safe:animate-pulse" aria-hidden>🤝</p>
                <h2 className="text-2xl font-semibold">{r.waiting ? `Waiting for ${buddy}…` : "Getting your next customer…"}</h2>
                {r.waiting && <p className="text-lg text-muted">You finished this checkpoint. The car moves when {buddy} has finished too. Cheer them on!</p>}
              </div>
            )}

            {r.status === "running" && signals.length > 0 && (
              <div className="space-y-1">
                <div className="flex flex-wrap justify-center gap-1.5" role="group" aria-label={`Say something to ${buddy}`}>
                  {signals.map((sg) => (
                    <button key={sg.code} onClick={() => onSignal(sg.code, sg.emoji)} disabled={signalCooling} aria-label={sg.label}
                      className="flex h-11 min-w-11 items-center justify-center rounded-xl bg-paper px-2 text-xl ring-1 ring-line active:scale-95 disabled:opacity-40"><span aria-hidden>{sg.emoji}</span></button>
                  ))}
                </div>
                <p role="status" aria-live="polite" className="min-h-6 text-center text-base font-bold text-[#7a4e0a]">{heard ? `★ ${heard.nick}: ${heard.emoji} ${heard.label}` : ""}</p>
              </div>
            )}

            {r.status === "finished" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl motion-safe:animate-bounce" aria-hidden>🏆</p>
                <h2 className="text-2xl font-semibold">You did it together!</h2>
                <p className="text-lg">The car crossed the line. Your car now has: <b>{r.reward?.car.name ?? r.car?.name}</b>.</p>
                {r.reward?.street_win && <p className="rounded-xl bg-[#fff3cf] p-3 text-lg text-[#6b4a00]">🎏 That is a win for your street, too (once a day for each pair of buddies).</p>}
                <div className="flex gap-2">
                  {buddyId && <button onClick={() => void act(() => startRace(childId, buddyId))} disabled={busy} className="h-14 flex-1 rounded-2xl bg-[#f6a21e] text-lg font-extrabold text-[#3a2412] disabled:opacity-50">Race again</button>}
                  <button onClick={onClose} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white">Back to the street</button>
                </div>
              </div>
            )}
            {r.status === "timeup" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl" aria-hidden>⏱</p>
                <h2 className="text-2xl font-semibold">Time&apos;s up. So close!</h2>
                <p className="text-lg">Your car got to checkpoint <b>{progress}</b> of {total}. Every question you answered helped you learn. Try again whenever you like.</p>
                <div className="flex gap-2">
                  {buddyId && <button onClick={() => void act(() => startRace(childId, buddyId))} disabled={busy} className="h-14 flex-1 rounded-2xl bg-[#f6a21e] text-lg font-extrabold text-[#3a2412] disabled:opacity-50">Race again</button>}
                  <button onClick={onClose} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white">Back to the street</button>
                </div>
              </div>
            )}

            {r.status === "running" && <button onClick={() => void act(() => cancelRace(childId))} disabled={busy} className="mx-auto text-sm font-semibold text-muted underline disabled:opacity-50">Stop the race</button>}
            <p className="text-center text-xs text-muted">{r.label}</p>
          </div>
        )}
      </div>
    </div>
  );
}

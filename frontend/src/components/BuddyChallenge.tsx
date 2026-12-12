"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  answerOrder, ApiError, cancelDuel, getDuel, hintOrder, joinDuel, readyDuel, sendDuel, shownOrder, skipOrder, startDuel,
  type DuelCard, type DuelState, type MarketOrder,
} from "@/lib/api";

type Outcome = { kind: "served" | "learned"; message: string; answer?: string; explain?: string | null };

const STEP: Record<string, string> = { reading: "is reading their card", making: "is making a challenge for you", answering: "is working on your challenge", done: "has finished your challenge" };

function Card({ card, who }: { card: DuelCard; who: string }) {
  return (
    <div className="space-y-2 rounded-2xl bg-white p-4 ring-1 ring-line">
      <p className="text-xs font-bold tracking-wider text-[#1f6f78] uppercase">{who}</p>
      <h3 className="text-2xl font-semibold">{card.title}</h3>
      <ol className="list-decimal space-y-1.5 pl-6 text-lg leading-snug">{card.steps.map((t) => <li key={t}>{t}</li>)}</ol>
      <p className="rounded-xl bg-[#e6f4f1] px-3 py-2 text-lg text-[#14504f]"><span aria-hidden>✏️ </span>{card.example}</p>
    </div>
  );
}

function Chips({ label, items, value, onPick }: { label: string; items: string[]; value: number; onPick: (i: number) => void }) {
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-bold tracking-wide text-muted uppercase">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {items.map((t, i) => (
          <button key={t} type="button" aria-pressed={value === i} onClick={() => onPick(i)}
            className={`min-h-11 rounded-xl px-3.5 py-2 text-base font-semibold ring-1 ring-line ${value === i ? "bg-[#1f6f78] text-white ring-[#1f6f78]" : "bg-white active:bg-[#e6f4f1]"}`}>{t}</button>
        ))}
      </div>
    </fieldset>
  );
}

/**
 * Buddy Challenge: two buddies learn a concept together, one half each. Each reads their own card, then builds a challenge for the other from
 * fixed choices (how hard, which numbers, which story, which cheer: never typed words) and sends it. Each answers the challenge they were
 * sent, and can read the card of the half their buddy learned first. They finish together and share a sticker. It is send-and-reply: nobody
 * has to be here at the same time, and it feels live when both are (the screen looks again every few seconds). No loser, and a child never
 * sees a buddy's name, score or whether they were right.
 */
export function BuddyChallenge({ childId, buddyId, onClose }: { childId: string; buddyId: string | null; onClose: () => void }) {
  const [r, setR] = useState<DuelState | null>(null);
  const [picking, setPicking] = useState(false); // after a finished challenge: choose another concept
  const [level, setLevel] = useState(0), [pick, setPick] = useState(0), [story, setStory] = useState(0), [cheer, setCheer] = useState(1);
  const [entry, setEntry] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [kept, setKept] = useState<MarketOrder | null>(null); // the question stays on screen under its explanation
  const [hint, setHint] = useState<string | null>(null);
  const [nudge, setNudge] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(true);
  const outcomeRef = useRef<Outcome | null>(null);
  useEffect(() => { outcomeRef.current = outcome; }, [outcome]);

  const fail = useCallback((e: unknown) => { if (mounted.current) setError(e instanceof ApiError ? e.message : "Can't reach the challenge board. Try again in a moment."); }, []);
  const look = useCallback(async () => {
    try { const s = await getDuel(childId); if (mounted.current) setR(s); } catch (e) { fail(e); }
  }, [childId, fail]);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the first look at the shared challenge is fetched when the board opens
  useEffect(() => { mounted.current = true; void look(); return () => { mounted.current = false; }; }, [look]);
  useEffect(() => { const t = setInterval(() => void look(), 3000); return () => clearInterval(t); }, [look]);

  const order = r?.phase === "answer" ? r.order ?? null : null;
  const orderId = order?.id;
  const shownFor = useRef<string | null>(null);
  useEffect(() => {
    if (!orderId || outcome || shownFor.current === orderId) return;
    shownFor.current = orderId;
    void shownOrder(childId, orderId).catch(() => { /* only the timing is lost */ });
  }, [orderId, outcome, childId]);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the entry and hints belong to one question
  useEffect(() => { setEntry(""); setNudge(""); setHint(null); }, [orderId]);

  async function act(fn: () => Promise<DuelState>) {
    setBusy(true); setError("");
    try { const s = await fn(); if (mounted.current) { setR(s); setPicking(false); } } catch (e) { fail(e); } finally { setBusy(false); }
  }
  const serve = useCallback(async () => {
    if (!order || !entry || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const a = await answerOrder(childId, order.id, entry);
      if (a.done) { setKept(order); setOutcome({ kind: a.correct ? "served" : "learned", message: a.message, answer: a.answer, explain: a.explain }); void look(); }
      else { setNudge(a.hint ?? a.message); setHint(a.hint ?? null); setEntry(""); }
    } catch (e) { fail(e); } finally { setBusy(false); }
  }, [order, entry, busy, outcome, childId, look, fail]);
  async function help() {
    if (!order || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const h = await hintOrder(childId, order.id);
      if (h.done) { setKept(order); setOutcome({ kind: "learned", message: h.message ?? "Here is how it goes.", answer: h.answer, explain: h.explain }); void look(); } else setHint(h.hint ?? null);
    } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function skip() {
    if (!order || busy || outcome) return;
    setBusy(true);
    try { await skipOrder(childId, order.id); await look(); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  const next = () => { setOutcome(null); setKept(null); void look(); };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") return onClose();
      if (outcome) { if (e.key === "Enter") next(); return; }
      if (!order) return;
      if (/^\d$/.test(e.key)) setEntry((v) => (v.length < 9 ? v + e.key : v));
      else if (e.key === "Backspace") setEntry((v) => v.slice(0, -1));
      else if (e.key === "Enter") void serve();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const buddy = r?.buddy?.nickname ?? "your buddy";
  const status = picking ? "none" : r?.status;
  const shown = kept ?? order;
  const preview = r?.previews?.[level * 9 + pick * 3 + story];

  return (
    <div className="absolute inset-0 z-20 grid place-items-center bg-[#1e1a28]/75 p-2 sm:p-4" role="dialog" aria-label="Buddy Challenge">
      <div className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-3xl bg-card shadow-2xl">
        <header className="flex items-center gap-3 border-b border-line bg-[#1f6f78] px-4 py-3 text-white">
          <span className="text-3xl" aria-hidden>{r?.concept?.emoji && status !== "none" ? r.concept.emoji : "🎯"}</span>
          <div className="min-w-0 flex-1">
            <p className="text-xl leading-tight font-extrabold">{r?.concept && status !== "none" ? r.concept.title : "Buddy Challenge"}</p>
            <p className="truncate text-sm font-semibold opacity-85">{r?.buddy && status !== "none" ? `You and ${buddy} learn it together` : "Learn together, challenge each other"}</p>
          </div>
          <button onClick={onClose} className="shrink-0 rounded-xl bg-white/85 px-3 py-2 text-sm font-bold text-[#1e1a28]">Back<span className="sr-only sm:not-sr-only"> to the street</span></button>
        </header>

        {error && <p role="alert" className="m-3 rounded-xl bg-check-bg px-4 py-3 text-center text-check">{error}</p>}
        {!r && !error && <p className="p-10 text-center text-xl text-muted">Opening the challenge board…</p>}

        {r && (
          <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
            {outcome && shown ? (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl motion-safe:animate-bounce" aria-hidden>{outcome.kind === "served" ? "🎉" : "💡"}</p>
                <h2 className="text-2xl font-semibold">{outcome.message}</h2>
                {outcome.answer && <p className="text-lg">The answer is <b className="text-2xl">{shown.unit === "₹" ? "₹" : ""}{Number(outcome.answer).toLocaleString("en-IN")}{shown.unit === "cm" || shown.unit === "m" ? ` ${shown.unit}` : ""}</b>.</p>}
                {outcome.explain && <p className="rounded-xl bg-white p-3 text-left text-lg ring-1 ring-line">{outcome.explain}</p>}
                <button onClick={next} autoFocus className="h-14 w-full rounded-2xl bg-[#1f6f78] text-xl font-semibold text-white">Next</button>
              </div>
            ) : (
              <>
                {status === "none" && (
                  <div className="space-y-3">
                    <h2 className="text-2xl font-semibold">{buddyId ? "Pick something to learn together" : "No challenge right now"}</h2>
                    <p className="text-lg text-muted">{buddyId ? "You each learn a different half. Then you challenge each other, and you only finish when you have both answered." : "Start one from the street when your buddy is here."}</p>
                    {buddyId && r.concepts.map((c) => {
                      const got = r.stickers?.includes(c.key);
                      return (
                        <button key={c.key} onClick={() => void act(() => startDuel(childId, buddyId, c.key))} disabled={busy}
                          className="flex w-full items-center gap-3 rounded-2xl bg-paper p-4 text-left ring-1 ring-line active:bg-[#e6f4f1] disabled:opacity-50">
                          <span className="text-4xl" aria-hidden>{c.emoji}</span>
                          <span className="min-w-0 flex-1">
                            <span className="block text-xl font-semibold">{c.title}{got ? " ✓" : ""}</span>
                            <span className="block text-base text-muted">{c.tagline}</span>
                            <span className="mt-1 block text-sm font-bold text-[#1f6f78]">{c.halves.join(" + ")}</span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}

                {status === "lobby" && r.role === "starter" && (
                  <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                    <p className="text-5xl motion-safe:animate-pulse" aria-hidden>⏳</p>
                    <h2 className="text-2xl font-semibold">Waiting for {buddy}…</h2>
                    <p className="text-lg text-muted">They will see your invitation on the street. You do not have to wait here: it stays for a day.</p>
                    <button onClick={() => void act(() => cancelDuel(childId))} disabled={busy} className="h-12 w-full rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">Never mind</button>
                  </div>
                )}
                {status === "lobby" && r.role === "guest" && r.concept && (
                  <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                    <p className="text-6xl" aria-hidden>{r.concept.emoji}</p>
                    <h2 className="text-2xl font-semibold">{buddy} wants to learn {r.concept.title} with you!</h2>
                    <p className="text-lg text-muted">{r.concept.tagline} You will each learn a different half, then challenge each other.</p>
                    <button onClick={() => void act(() => joinDuel(childId))} disabled={busy} className="h-14 w-full rounded-2xl bg-[#1f6f78] text-xl font-extrabold text-white disabled:opacity-50">{busy ? "…" : "Let's do it!"}</button>
                    <button onClick={() => void act(() => cancelDuel(childId))} disabled={busy} className="h-12 w-full rounded-2xl font-semibold text-muted underline disabled:opacity-50">Not now</button>
                  </div>
                )}

                {status === "running" && r.phase === "learn" && r.my_half && (
                  <>
                    <p className="text-lg">You are learning <b>half of it</b>. Read your card, then you will make a challenge for {buddy} about it.</p>
                    <Card card={r.my_half} who="Your half" />
                    <button onClick={() => void act(() => readyDuel(childId))} disabled={busy} className="h-14 w-full rounded-2xl bg-[#1f6f78] text-xl font-extrabold text-white disabled:opacity-50">{busy ? "…" : "I'm ready"}</button>
                  </>
                )}

                {status === "running" && r.phase === "make" && r.menu && (
                  <>
                    <p className="text-lg">Make a challenge for {buddy} about <b>{r.my_half?.title.toLowerCase()}</b>. Pick from the choices.</p>
                    <Chips label="How hard?" items={r.menu.levels} value={level} onPick={setLevel} />
                    <Chips label="Which numbers?" items={Array.from({ length: r.menu.picks }, (_, i) => `Set ${i + 1}`)} value={pick} onPick={setPick} />
                    <Chips label="Which story?" items={r.menu.stories} value={story} onPick={setStory} />
                    <Chips label="Say something nice" items={r.menu.cheers} value={cheer} onPick={setCheer} />
                    {preview && <p aria-live="polite" className="rounded-2xl bg-white px-4 py-3 text-lg leading-snug ring-2 ring-[#1f6f78]/40"><span className="block text-xs font-bold tracking-wider text-[#1f6f78] uppercase">{buddy} will see</span>{preview}</p>}
                    <button onClick={() => void act(() => sendDuel(childId, { level, pick, story, cheer }))} disabled={busy} className="h-14 w-full rounded-2xl bg-[#1f6f78] text-xl font-extrabold text-white disabled:opacity-50">{busy ? "…" : `Send to ${buddy}`}</button>
                    {r.buddy_step && <p className="text-center text-sm text-muted">{buddy} {STEP[r.buddy_step]}.</p>}
                  </>
                )}

                {status === "running" && r.phase === "waiting_challenge" && (
                  <div className="space-y-2 rounded-2xl bg-paper p-5 text-center">
                    <p className="text-5xl motion-safe:animate-pulse" aria-hidden>📨</p>
                    <h2 className="text-2xl font-semibold">Sent! Now {buddy} makes one for you.</h2>
                    <p className="text-lg text-muted">{r.buddy_step ? `${buddy} ${STEP[r.buddy_step]}.` : ""} You can go and walk the street. The street will tell you when it is ready.</p>
                  </div>
                )}

                {status === "running" && r.phase === "answer" && order && (
                  <>
                    {r.cheer && <p className="text-center text-lg font-bold text-[#1f6f78]">{buddy} says: &ldquo;{r.cheer}&rdquo;</p>}
                    {r.buddy_half && (
                      <details open className="rounded-2xl bg-paper ring-1 ring-line">
                        <summary className="cursor-pointer px-4 py-3 text-lg font-semibold">What {buddy} learned: {r.buddy_half.title}</summary>
                        <div className="p-2 pt-0"><Card card={r.buddy_half} who={`${buddy}'s half`} /></div>
                      </details>
                    )}
                    <div className="flex items-start gap-3">
                      <span className="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-paper text-3xl ring-1 ring-line" aria-hidden>{order.customer.emoji}</span>
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-bold tracking-wide text-muted uppercase">{buddy}&apos;s challenge</p>
                        <p className="rounded-2xl rounded-tl-sm bg-paper px-4 py-3 text-xl leading-snug ring-1 ring-line">{order.text}</p>
                      </div>
                    </div>
                    {(hint || order.hint || nudge) && <p role="status" className="rounded-2xl bg-[#e9efff] px-4 py-3 text-lg text-[#1f3a7a]"><span aria-hidden>💡 </span>{hint ?? order.hint ?? nudge}</p>}
                    <div className="flex h-16 items-center justify-center rounded-2xl bg-white text-4xl font-bold tracking-wider ring-2 ring-line" aria-live="polite" aria-label={entry ? `Your answer ${entry}` : "Type your answer"}>
                      {order.unit === "₹" && <span className="mr-1 text-muted">₹</span>}
                      <span>{entry || <span className="text-muted/50">?</span>}</span>
                      {(order.unit === "cm" || order.unit === "m") && <span className="ml-2 text-2xl text-muted">{order.unit}</span>}
                    </div>
                    <div className="grid grid-cols-3 gap-2" role="group" aria-label="Number pad">
                      {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
                        <button key={d} onClick={() => setEntry((v) => (v.length < 9 ? v + d : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40">{d}</button>
                      ))}
                      <button onClick={() => setEntry((v) => v.slice(0, -1))} aria-label="Delete" className="h-14 rounded-2xl bg-paper text-2xl ring-1 ring-line">⌫</button>
                      <button onClick={() => setEntry((v) => (v.length < 9 ? v + "0" : v))} className="h-14 rounded-2xl bg-paper text-2xl font-semibold ring-1 ring-line active:bg-[#f6c63a]/40">0</button>
                      <button onClick={() => void serve()} disabled={!entry || busy} className="h-14 rounded-2xl bg-[#1f6f78] text-lg font-extrabold text-white disabled:opacity-40">{busy ? "…" : "Answer"}</button>
                    </div>
                    <div className="flex gap-2">
                      <button onClick={() => void help()} disabled={busy} className="h-12 flex-1 rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">{hint || order.hint ? "Another hint" : "Give me a hint"}</button>
                      <button onClick={() => void skip()} disabled={busy} className="h-12 rounded-2xl px-4 font-semibold text-muted underline disabled:opacity-50">Skip this one</button>
                    </div>
                  </>
                )}

                {status === "running" && (r.phase === "waiting_buddy" || r.phase === "finishing") && (
                  <div className="space-y-2 rounded-2xl bg-paper p-5 text-center">
                    <p className="text-5xl motion-safe:animate-pulse" aria-hidden>🤝</p>
                    <h2 className="text-2xl font-semibold">You have done yours. Now {buddy} answers yours.</h2>
                    <p className="text-lg text-muted">{r.buddy_step ? `${buddy} ${STEP[r.buddy_step]}.` : ""} You finish together, so you can come back later.</p>
                  </div>
                )}

                {status === "finished" && r.concept && (
                  <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                    <p className="text-6xl motion-safe:animate-bounce" aria-hidden>🏅</p>
                    <h2 className="text-2xl font-semibold">You learned {r.concept.title} together!</h2>
                    <p className="text-lg">You each learned a half and taught it to the other. That is a sticker for the two of you.</p>
                    <div className="flex flex-wrap justify-center gap-2" aria-label="Your stickers">
                      {r.concepts.map((c) => <span key={c.key} className={`rounded-xl px-3 py-2 text-base font-semibold ring-1 ring-line ${r.stickers?.includes(c.key) ? "bg-[#fff3cf]" : "bg-white opacity-50"}`}><span aria-hidden>{c.emoji}</span> {c.title}</span>)}
                    </div>
                    <div className="flex gap-2">
                      {buddyId && <button onClick={() => setPicking(true)} className="h-14 flex-1 rounded-2xl bg-[#1f6f78] text-lg font-extrabold text-white">Another challenge</button>}
                      <button onClick={onClose} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white">Back to the street</button>
                    </div>
                  </div>
                )}

                {status === "running" && <button onClick={() => void act(() => cancelDuel(childId))} disabled={busy} className="mx-auto text-sm font-semibold text-muted underline disabled:opacity-50">Stop this challenge</button>}
              </>
            )}
            <p className="text-center text-xs text-muted">{r.label}</p>
          </div>
        )}
      </div>
    </div>
  );
}

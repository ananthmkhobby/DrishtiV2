"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  answerOrder, ApiError, getMarket, getShowdown, hintOrder, shownOrder, skipOrder, startShowdown,
  type MarketOrder, type MarketState, type ShowdownState,
} from "@/lib/api";

type Outcome = { kind: "served" | "learned"; message: string; answer?: string; explain?: string | null; tip: number };
type Mode = "solo" | "showdown" | "job";

/** A stage of a delivery job: the question the job engine sent for the place the child has reached. */
export interface JobStageProps { order: MarketOrder; title: string; subtitle: string; emoji: string; story?: string | null; onRead?: () => void }

const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

/**
 * Market Day: customers bring maths orders to the child's stall. The maths is the game, so nothing here says "quiz" or "test".
 * Street Showdown: the same customers, but a whole school serves them together against one clock.
 * Job: a stage of a delivery. The child has walked to the shop or the door, and this is the question there (maths, science or a life skill).
 * Help is always one tap away, a miss is never a dead end, nothing sends a child to an adult, and children see only counts of each
 * other: never a name, a score or a ranking.
 */
export function MarketStall({ childId, onClose, mode: first = "solo", job, onJobDone }: { childId: string; onClose: () => void; mode?: Mode; job?: JobStageProps; onJobDone?: () => void }) {
  const [mode, setMode] = useState<Mode>(first);
  const [m, setM] = useState<MarketState | null>(null);
  const [sd, setSd] = useState<ShowdownState | null>(null);
  const [jo, setJo] = useState<MarketOrder | null>(job?.order ?? null); // a job stage's question, kept here so hints can be added to it
  const [wrongPicks, setWrongPicks] = useState<number[]>([]);
  const [entry, setEntry] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [nudge, setNudge] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [shake, setShake] = useState(0);
  const [deadline, setDeadline] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const mounted = useRef(true);
  const outcomeRef = useRef<Outcome | null>(null);
  useEffect(() => { outcomeRef.current = outcome; }, [outcome]);

  const fail = useCallback((e: unknown) => { if (mounted.current) setError(e instanceof ApiError ? e.message : "Can't reach the market. Try again in a moment."); }, []);

  const applyShowdown = useCallback((s: ShowdownState, keepOrder: boolean) => {
    setSd((prev) => (keepOrder && prev && s.status === "running" ? { ...s, order: prev.order } : s)); // an order being finished stays on screen until "Next"
    setDeadline(Date.now() + (s.showdown?.ends_in ?? 0) * 1000);
  }, []);

  const load = useCallback(async () => {
    try {
      if (mode === "job") { /* the page already has the question */ }
      else if (mode === "solo") { const s = await getMarket(childId); if (mounted.current) setM(s); }
      else { const s = await getShowdown(childId); if (mounted.current) applyShowdown(s, false); }
      if (mounted.current) { setEntry(""); setNudge(""); setOutcome(null); setError(""); }
    } catch (e) { fail(e); }
  }, [childId, mode, applyShowdown, fail]);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the stall's state is fetched when it opens, and again when the mode changes
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; }; }, [load]);

  /** A round is shared, so look at it every few seconds: the team bar and the clock. */
  const poll = useCallback(async () => {
    try { const s = await getShowdown(childId); if (mounted.current) applyShowdown(s, !!outcomeRef.current); } catch { /* the next look will try again */ }
  }, [childId, applyShowdown]);
  useEffect(() => {
    if (mode !== "showdown") return;
    const t = setInterval(() => void poll(), 2500);
    return () => clearInterval(t);
  }, [mode, poll]);
  useEffect(() => {
    if (mode !== "showdown") return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [mode]);

  const order: MarketOrder | null = mode === "solo" ? m?.order ?? null : mode === "job" ? jo : sd?.status === "running" ? sd.order : null;
  // Tell the server when the question is really on the screen, so "how long did they take" is measured from then and not from when it was made.
  const shownFor = useRef<string | null>(null);
  const orderId = order?.id;
  useEffect(() => {
    if (!orderId || outcome || shownFor.current === orderId) return;
    shownFor.current = orderId;
    void shownOrder(childId, orderId).catch(() => { /* a missed ping only means no timing for this one */ });
  }, [orderId, outcome, childId]);

  const patchOrder = useCallback((fn: (o: MarketOrder) => MarketOrder) => {
    if (mode === "solo") setM((s) => (s && s.order ? { ...s, order: fn(s.order) } : s));
    else if (mode === "job") setJo((o) => (o ? fn(o) : o));
    else setSd((s) => (s && s.order ? { ...s, order: fn(s.order) } : s));
  }, [mode]);

  /** An order just finished: bring the coins, the team bar and the school's meter up to date, but keep this order on screen until "Next". */
  const refreshCounts = useCallback(async () => {
    if (mode === "showdown") return poll();
    if (mode === "job") return; // the page looks at the job again when this stage is finished
    try { const s = await getMarket(childId); if (mounted.current) setM((prev) => (prev ? { ...s, order: prev.order } : s)); } catch { /* the next customer will fetch it again */ }
  }, [childId, mode, poll]);

  const serve = useCallback(async (picked?: string) => {
    const text = picked ?? entry;
    if (!order || !text || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const r = await answerOrder(childId, order.id, text);
      if (r.done) { setOutcome({ kind: r.correct ? "served" : "learned", message: r.message, answer: r.answer, explain: r.explain, tip: r.tip ?? 0 }); void refreshCounts(); }
      else { setNudge(r.hint ?? r.message); setShake((n) => n + 1); setEntry(""); if (picked !== undefined) setWrongPicks((w) => [...w, Number(picked)]); patchOrder((o) => ({ ...o, hint: r.hint ?? o.hint, tries: o.tries + 1 })); }
    } catch (e) { fail(e); } finally { setBusy(false); }
  }, [order, entry, busy, outcome, childId, refreshCounts, patchOrder, fail]);

  async function help() {
    if (!order || busy || outcome) return;
    setBusy(true); setError("");
    try {
      const r = await hintOrder(childId, order.id);
      if (r.done) { setOutcome({ kind: "learned", message: r.message ?? "Here is how it goes.", answer: r.answer, explain: r.explain, tip: 0 }); void refreshCounts(); }
      else patchOrder((o) => ({ ...o, hint: r.hint ?? null }));
    } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function skip() {
    if (!order || busy || outcome) return;
    setBusy(true);
    try { await skipOrder(childId, order.id); if (mode === "job") onJobDone?.(); else await load(); } catch (e) { fail(e); } finally { setBusy(false); }
  }
  async function begin() {
    setBusy(true); setError("");
    try { const s = await startShowdown(childId); applyShowdown(s, false); setOutcome(null); } catch (e) { fail(e); } finally { setBusy(false); }
  }

  // a real keyboard works too: digits, Backspace, Enter
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") return onClose();
      if (outcome) { if (e.key === "Enter") void (mode === "job" ? onJobDone?.() : load()); return; }
      if (!order || order.options) return;
      if (/^\d$/.test(e.key)) setEntry((v) => (v.length < 9 ? v + e.key : v));
      else if (e.key === "Backspace") setEntry((v) => v.slice(0, -1));
      else if (e.key === "Enter") void serve();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [outcome, order, serve, load, onClose, mode, onJobDone]);

  const team = m?.team;
  const stall = m?.stall;
  const live = mode === "showdown" && sd?.status === "running" ? sd : null;
  const left = live ? Math.max(0, Math.ceil((deadline - now) / 1000)) : 0;
  const dots = mode === "job" ? null : mode === "solo" ? (m ? { done: m.today.shift.done, of: m.today.shift.of } : null) : sd?.you.joined ? { done: sd.you.done, of: sd.you.of } : null;
  const ready = mode === "solo" ? !!m : mode === "job" ? !!jo : !!sd;
  const title = mode === "solo" ? "Market Day" : mode === "job" ? job?.title ?? "Delivery" : "Street Showdown";

  return (
    <div className="absolute inset-0 z-20 grid place-items-center bg-[#1e1a28]/75 p-2 sm:p-4" role="dialog" aria-label={title}>
      <div className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-3xl bg-card shadow-2xl">
        <header className={`flex items-center gap-3 border-b border-line px-4 py-3 ${mode === "solo" ? "bg-[#f6c63a] text-[#3a2412]" : mode === "job" ? "bg-[#2f7a4a] text-white" : "bg-[#183460] text-white"}`}>
          <span className="text-3xl" aria-hidden>{mode === "solo" ? "🧺" : mode === "job" ? job?.emoji ?? "📦" : "🎪"}</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xl leading-tight font-extrabold">{mode === "solo" ? order?.stall ?? "Market Day" : mode === "job" ? job?.title ?? "Delivery" : "Street Showdown"}</p>
            <p className="truncate text-sm font-semibold opacity-80">
              {mode === "solo"
                ? stall ? `${stall.title}${stall.next_at ? ` · ${Math.max(0, stall.next_at - stall.served_total)} more orders to grow` : ""}` : "Opening the stall…"
                : mode === "job" ? job?.subtitle ?? ""
                : "Your whole school against the clock"}
            </p>
          </div>
          <button onClick={mode === "showdown" ? () => setMode("solo") : onClose} className="shrink-0 rounded-xl bg-white/80 px-3 py-2 text-sm font-bold text-[#1e1a28]">{mode === "showdown" ? "Back to the stall" : "Back to the street"}</button>
        </header>

        {!ready && !error && <p className="p-10 text-center text-xl text-muted">{mode === "solo" ? "Setting up the stall…" : "Looking for the showdown…"}</p>}
        {error && <p role="alert" className="m-3 rounded-xl bg-check-bg px-4 py-3 text-center text-check">{error}</p>}

        {ready && (
          <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
            {/* the clock and the team: numbers only */}
            {live?.showdown && (
              <div className="rounded-2xl bg-[#183460] px-4 py-3 text-white">
                <div className="flex items-baseline justify-between gap-2">
                  <p className="text-2xl font-extrabold tabular-nums" aria-label={`${left} seconds left`}>⏱ {clock(left)}</p>
                  <p className="text-sm font-semibold">🧑‍🤝‍🧑 {live.showdown.players} {live.showdown.players === 1 ? "child is" : "children are"} playing</p>
                </div>
                <div className="mt-2 h-4 overflow-hidden rounded-full bg-white/20" role="progressbar" aria-label="Orders served by the street" aria-valuemin={0} aria-valuemax={live.showdown.goal} aria-valuenow={Math.min(live.showdown.served, live.showdown.goal)}>
                  <div className="h-full rounded-full bg-[#f6c63a] transition-all duration-700" style={{ width: `${Math.min(100, (live.showdown.served / Math.max(1, live.showdown.goal)) * 100)}%` }} />
                </div>
                <p className="mt-1 text-sm font-semibold tabular-nums">{live.showdown.served} of {live.showdown.goal} orders served. Serve them together!</p>
              </div>
            )}

            {mode === "job" && job?.story && (
              <p className="rounded-2xl bg-[#fff4d6] px-4 py-3 text-base leading-snug text-[#3a2412] ring-1 ring-[#f6c63a]/60"><span aria-hidden>{"\u{1F4D6}"}</span> {job.story}</p>
            )}
            {mode === "job" && job?.onRead && typeof window !== "undefined" && "speechSynthesis" in window && (
              <button onClick={job.onRead} className="flex min-h-11 items-center gap-2 self-start rounded-full bg-paper px-4 text-sm font-bold text-ink ring-1 ring-line"><span aria-hidden>{"\u{1F50A}"}</span> Read it to me</button>
            )}
            {dots && (
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-1.5" aria-label={`${dots.done} of ${dots.of} customers`}>
                  {Array.from({ length: dots.of }, (_, i) => (
                    <span key={i} className={`grid h-7 w-7 place-items-center rounded-full text-sm font-bold ${i < dots.done ? "bg-[#f6c63a] text-[#3a2412]" : "bg-paper text-muted ring-1 ring-line"}`}>{i < dots.done ? "✓" : i + 1}</span>
                  ))}
                </div>
                {mode === "solo" && m && (
                  <p className="text-sm font-semibold text-muted">
                    <span title="Tips earned today">🪙 {m.today.tips}</span>
                    {m.streak >= 2 && <span className="ml-3 text-[#c2410c]" title="Right first time, in a row">🔥 {m.streak} in a row</span>}
                  </p>
                )}
              </div>
            )}

            {mode === "solo" && m && !m.open && !outcome && (
              <div className="space-y-3 rounded-2xl bg-paper p-6 text-center">
                <p className="text-5xl" aria-hidden>🌙</p>
                <h2 className="text-2xl font-semibold">The market is closing for today</h2>
                <p className="text-lg text-muted">You served {m.today.served} {m.today.served === 1 ? "customer" : "customers"} and earned {m.today.tips} tips. Come back tomorrow: new customers will be waiting.</p>
                <button onClick={onClose} className="h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white">Back to the street</button>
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

                {(order.hint || nudge) && (
                  <p role="status" className="rounded-2xl bg-[#e9efff] px-4 py-3 text-lg text-[#1f3a7a]"><span aria-hidden>💡 </span>{order.hint ?? nudge}</p>
                )}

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
                <div key={shake} className={`flex h-16 items-center justify-center rounded-2xl bg-white text-4xl font-bold tracking-wider ring-2 ring-line ${shake ? "motion-safe:animate-[wiggle_0.35s]" : ""}`} aria-live="polite" aria-label={entry ? `Your answer ${entry}` : "Type your answer"}>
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
                    <button onClick={() => void serve()} disabled={!entry || busy} className="h-14 rounded-2xl bg-[#f6a21e] text-lg font-extrabold text-[#3a2412] disabled:opacity-40">{busy ? "…" : "Serve!"}</button>
                  </div>
                  </>
                )}

                <div className="flex gap-2">
                  <button onClick={() => void help()} disabled={busy} className="h-12 flex-1 rounded-2xl bg-white font-semibold ring-1 ring-line disabled:opacity-50">{order.hint ? "Another hint" : "Give me a hint"}</button>
                  <button onClick={() => void skip()} disabled={busy} className="h-12 rounded-2xl px-4 font-semibold text-muted underline disabled:opacity-50">{mode === "job" ? "Skip this one" : "Next customer"}</button>
                </div>
              </>
            )}

            {outcome && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl motion-safe:animate-bounce" aria-hidden>{outcome.kind === "served" ? "🎉" : "💡"}</p>
                <h2 className="text-2xl font-semibold">{outcome.message}</h2>
                {outcome.answer && (order?.options
                  ? <p className="text-lg">The answer is <b className="text-xl">{order.options[Number(outcome.answer)]}</b></p>
                  : <p className="text-lg">The answer is <b className="text-2xl">{order?.unit === "₹" ? "₹" : ""}{Number(outcome.answer).toLocaleString("en-IN")}{order?.unit === "cm" ? " cm" : ""}</b>.</p>)}
                {outcome.explain && <p className="rounded-xl bg-white p-3 text-left text-lg ring-1 ring-line">{outcome.explain}</p>}
                {outcome.kind === "served" && outcome.tip > 0 && <p className="text-lg font-semibold text-[#8a5a00]">{"🪙".repeat(outcome.tip)} +{outcome.tip} {outcome.tip === 1 ? "tip" : "tips"}</p>}
                <button onClick={() => void (mode === "job" ? onJobDone?.() : load())} autoFocus className="h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white">{mode === "showdown" ? "Next" : mode === "job" ? "Continue" : "Next customer"}</button>
              </div>
            )}

            {/* showdown: before, between and after a round */}
            {mode === "showdown" && sd && !outcome && sd.status === "running" && !sd.you.joined && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-5xl" aria-hidden>🎪</p>
                <h2 className="text-2xl font-semibold">A showdown is on!</h2>
                <p className="text-lg text-muted">{sd.showdown?.players ?? 0} {sd.showdown?.players === 1 ? "classmate is" : "classmates are"} serving customers. Jump in and help your street beat the clock.</p>
                <button onClick={() => void begin()} disabled={busy} className="h-14 w-full rounded-2xl bg-[#f6a21e] text-xl font-extrabold text-[#3a2412] disabled:opacity-50">{busy ? "…" : "Join the showdown"}</button>
              </div>
            )}
            {mode === "showdown" && sd && !outcome && sd.status === "running" && sd.you.joined && !order && (
              <div className="space-y-2 rounded-2xl bg-paper p-5 text-center">
                <p className="text-5xl" aria-hidden>📣</p>
                <h2 className="text-2xl font-semibold">Your customers are all served!</h2>
                <p className="text-lg text-muted">You served {sd.you.served} of {sd.you.of}. Now cheer on your classmates: the street wins together.</p>
              </div>
            )}
            {mode === "showdown" && sd && !outcome && sd.status === "none" && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-5xl" aria-hidden>{sd.can_start ? "🎪" : "🌙"}</p>
                <h2 className="text-2xl font-semibold">{sd.can_start ? "Start a Street Showdown" : "The street is resting"}</h2>
                <p className="text-lg text-muted">
                  {sd.can_start
                    ? "Three minutes. Every classmate who joins serves up to 5 customers, and when enough orders are served your street lights up with bunting and lanterns for everyone."
                    : "Your street has had all its showdowns for today. Come back tomorrow!"}
                </p>
                {sd.can_start && <button onClick={() => void begin()} disabled={busy} className="h-14 w-full rounded-2xl bg-[#f6a21e] text-xl font-extrabold text-[#3a2412] disabled:opacity-50">{busy ? "…" : "Start the showdown"}</button>}
                {sd.can_start && <p className="text-sm text-muted">{sd.rounds_left} {sd.rounds_left === 1 ? "showdown" : "showdowns"} left today. No names or scores are ever shown.</p>}
              </div>
            )}
            {mode === "showdown" && sd && !outcome && (sd.status === "won" || sd.status === "timeup") && (
              <div className="space-y-3 rounded-2xl bg-paper p-5 text-center">
                <p className="text-6xl motion-safe:animate-bounce" aria-hidden>{sd.status === "won" ? "🏆" : "⏱"}</p>
                <h2 className="text-2xl font-semibold">{sd.status === "won" ? "Your street beat the clock!" : "Time's up. So close!"}</h2>
                <p className="text-lg">Together you served <b>{sd.showdown?.served}</b> of {sd.showdown?.goal} orders{sd.you.joined ? `, and you served ${sd.you.served} of your ${sd.you.of}` : ""}.</p>
                {sd.status === "won" && sd.festival.level > 0 && <p className="rounded-xl bg-[#fff3cf] p-3 text-lg text-[#6b4a00]">🎏 Your street is dressed up{sd.festival.next_at ? `. ${Math.max(0, sd.festival.next_at - sd.festival.wins)} more ${sd.festival.next_at - sd.festival.wins === 1 ? "win" : "wins"} for even more lights!` : " with every light on!"}</p>}
                {sd.status === "timeup" && <p className="text-lg text-muted">Every order you served helped. The street can try again.</p>}
                <div className="flex gap-2">
                  {sd.can_start && <button onClick={() => void begin()} disabled={busy} className="h-14 flex-1 rounded-2xl bg-[#f6a21e] text-lg font-extrabold text-[#3a2412] disabled:opacity-50">Play another round</button>}
                  <button onClick={onClose} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white">Back to the street</button>
                </div>
              </div>
            )}

            {/* at the stall: the school's street fair, and a way into a showdown */}
            {mode === "solo" && team?.enabled && team.goal ? (
              <div className="rounded-2xl bg-[#183460] px-4 py-3 text-white">
                <div className="flex items-baseline justify-between gap-2"><p className="font-bold">🎪 Your school&apos;s street fair</p><p className="text-sm font-semibold tabular-nums">{team.served} / {team.goal} orders served today</p></div>
                <div className="mt-2 h-3 overflow-hidden rounded-full bg-white/20" role="progressbar" aria-valuemin={0} aria-valuemax={team.goal} aria-valuenow={Math.min(team.served ?? 0, team.goal)}>
                  <div className="h-full rounded-full bg-[#f6c63a] transition-all" style={{ width: `${Math.min(100, ((team.served ?? 0) / team.goal) * 100)}%` }} />
                </div>
                <p className="mt-1 text-xs opacity-80">{(team.served ?? 0) >= team.goal ? "The fair is open! Every stall at your school helped." : "Every order served at any stall in your school fills the bar. No names, just the team."}</p>
                <ShowdownTeaser childId={childId} onOpen={() => setMode("showdown")} />
              </div>
            ) : null}
            <p className="text-center text-xs text-muted">{mode === "solo" ? m?.label : mode === "job" ? "The shops, homes and friends in town are made up for this app." : sd?.label}</p>
          </div>
        )}
      </div>
    </div>
  );
}

/** Tells a child at the stall whether their school has a showdown on, and is the way in. */
function ShowdownTeaser({ childId, onOpen }: { childId: string; onOpen: () => void }) {
  const [s, setS] = useState<ShowdownState | null>(null);
  useEffect(() => {
    let live = true;
    const look = () => getShowdown(childId).then((x) => { if (live) setS(x); }).catch(() => {});
    look();
    const t = setInterval(look, 8000);
    return () => { live = false; clearInterval(t); };
  }, [childId]);
  const running = s?.status === "running";
  if (!s || (!running && !s.can_start)) return null;
  return (
    <button onClick={onOpen} className={`mt-3 w-full rounded-xl px-4 py-3 text-left font-bold ${running ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/15 text-white ring-1 ring-white/40"}`}>
      {running ? `🎪 A showdown is on! ${s.showdown?.players ?? 0} playing · ${s.showdown?.served ?? 0} of ${s.showdown?.goal ?? 0} served. Join in` : "🎪 Start a Street Showdown with your classmates"}
    </button>
  );
}

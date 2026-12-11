"use client";
import { useEffect, useRef, useState } from "react";
import { Neighbourhood3D, webglAvailable } from "@/lib/neighbourhood3d";
import { ApiError, townBefriend, townGive, townLeave, townSay, townTake, townTick, townWorld, type Child, type TownCast, type TownChallenge, type TownSnapshot } from "@/lib/api";

/**
 * Namma Bengaluru, in 3D: the walkable street from the ACI project (Market Street, Lake Road, School Lane, with the Metro, autos,
 * jacaranda and gulmohar trees). The people who live there are INVENTED "people of Bengaluru". Real friends a parent approved appear as
 * a made-up nickname and a person; the child arrives invisible and chooses when to be seen.
 */

const asEngineFriend = (f: TownCast) => ({ id: f.id, name: f.name, emoji: f.emoji, x: f.x, place: f.place, role: f.role, age: f.age, setting: f.setting });
const reduced = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The window on the idle screen: the real 3D street with the camera touring the invented neighbours. No real child ever appears here. */
export function TownPreview() {
  const host = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<"loading" | "ok" | "none">("loading");
  useEffect(() => {
    let e: Neighbourhood3D | null = null, tour: ReturnType<typeof setInterval> | undefined, dead = false;
    if (!webglAvailable()) { setTimeout(() => !dead && setState("none"), 0); return; }
    townWorld().then(({ friends }) => {
      if (dead || !host.current) return;
      e = new Neighbourhood3D(host.current, friends.map(asEngineFriend), { onNear: () => {}, reducedMotion: reduced() });
      e.setVisibleToOthers(false);
      setState("ok");
      let i = 0;
      const go = () => e?.walkToFriend(friends[i++ % friends.length].id);
      go();
      tour = setInterval(go, 9000);
    }).catch(() => !dead && setState("none"));
    return () => { dead = true; clearInterval(tour); e?.dispose(); };
  }, []);
  return (
    <div className="relative aspect-[16/8] w-full overflow-hidden rounded-3xl bg-[#f3d9ab] ring-1 ring-[#d4af6a]/40" aria-hidden>
      <div ref={host} className="absolute inset-0" />
      {state !== "ok" && <p className="absolute inset-0 grid place-items-center text-sm font-semibold text-[#6b5a35]">{state === "loading" ? "Waking up the street…" : "Namma Bengaluru"}</p>}
    </div>
  );
}

/** The real thing: walk the street, meet the invented people, and say hello to approved friends from a fixed list of phrases. */
export function Town({ child, onLeave, onLost }: { child: Child; onLeave: () => void; onLost: (e: unknown) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<Neighbourhood3D | null>(null);
  const me = useRef({ x: 8, z: 1.5 });
  const seen = useRef(false);
  const [cast, setCast] = useState<TownCast[] | null>(null);
  const [near, setNear] = useState<string | null>(null);
  const [snap, setSnap] = useState<TownSnapshot | null>(null);
  const [seeMe, setSeeMe] = useState(false);
  const [off, setOff] = useState(false);
  const [webgl, setWebgl] = useState(true);
  const [mine, setMine] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [pick, setPick] = useState<{ id: string; nick: string } | null>(null);      // a friend we are about to challenge
  const [taking, setTaking] = useState<TownChallenge | null>(null);                    // a challenge we are answering
  const [answers, setAnswers] = useState<string[]>(["", "", ""]);
  const [done, setDone] = useState<{ score: number; of: number; right: number[] } | null>(null);
  const dismissed = useRef<Set<string>>(new Set());
  useEffect(() => { seen.current = seeMe; engine.current?.setVisibleToOthers(seeMe); }, [seeMe]);

  useEffect(() => { townWorld().then((w) => setCast(w.friends)).catch((e) => { onLost(e); setCast([]); }); }, [onLost]);

  useEffect(() => {
    if (!cast || !host.current) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- WebGL can only be probed in the browser, after mount
    if (!webglAvailable()) { setWebgl(false); return; }
    let e: Neighbourhood3D | null = null;
    try {
      e = new Neighbourhood3D(host.current, cast.map(asEngineFriend), {
        onNear: setNear, reducedMotion: reduced(), onMove: (x, z) => { me.current = { x, z }; },
      });
      e.setVisibleToOthers(seen.current);
      engine.current = e;
    } catch { setWebgl(false); }
    return () => { e?.dispose(); engine.current = null; };
  }, [cast]);

  useEffect(() => {
    let alive = true;
    async function tick() {
      try {
        const s = await townTick(child.id, me.current.x, me.current.z, seen.current);
        if (!alive) return;
        setSnap(s);
        engine.current?.setPlayers([...s.friends.map((f) => ({ id: f.id, nick: f.nick, avatar: f.avatar, x: f.x, z: f.z, buddy: true })), ...s.nearby.map((f) => ({ id: f.id, nick: f.nick, avatar: f.avatar, x: f.x, z: f.z }))]);
        for (const say of s.says) engine.current?.showSignal(say.id, "💬");
        const first = s.challenges.find((c) => !dismissed.current.has(c.id));
        setTaking((cur) => cur ?? first ?? null);
        for (const r of s.results) setNote(`${r.nick} got ${r.score} of ${r.of} on your ${r.label}!`);
      } catch (e) {
        if (!alive) return;
        if (e instanceof ApiError && e.code === "TOWN_OFF") setOff(true); else onLost(e);
      }
    }
    tick();
    const id = setInterval(tick, 1500);
    return () => { alive = false; clearInterval(id); townLeave(child.id).catch(() => {}); };
  }, [child.id, onLost]);
  useEffect(() => { if (!note) return; const t = setTimeout(() => setNote(null), 6000); return () => clearTimeout(t); }, [note]);
  useEffect(() => { if (!mine) return; const t = setTimeout(() => setMine(null), 4000); return () => clearTimeout(t); }, [mine]);

  async function say(id: string, text: string) {
    setMine(text);
    try { await townSay(child.id, id); } catch (e) { if (!(e instanceof ApiError && e.code === "SLOW_DOWN")) onLost(e); }
  }
  async function ask(id: string) {
    try { const r = await townBefriend(child.id, id); setNote(r.message); setSnap((p) => p && { ...p, nearby: p.nearby.map((n) => n.id === id ? { ...n, asked: true } : n) }); }
    catch (e) { if (e instanceof ApiError && ["ALREADY_FRIENDS", "NOT_HERE", "SLOW_DOWN", "TOO_MANY_FRIENDS"].includes(e.code)) setNote(e.message); else onLost(e); }
  }
  async function give(kind: string, level: string) {
    if (!pick) return;
    try { await townGive(child.id, pick.id, kind, level); setNote(`Challenge sent to ${pick.nick}!`); setPick(null); }
    catch (e) { if (e instanceof ApiError && ["SLOW_DOWN", "NOT_A_FRIEND"].includes(e.code)) { setNote(e.message); setPick(null); } else onLost(e); }
  }
  async function submit() {
    if (!taking) return;
    try { setDone(await townTake(child.id, taking.id, answers.map((a) => parseInt(a, 10) || 0))); }
    catch (e) { if (e instanceof ApiError && e.code === "NOT_FOUND") { dismissed.current.add(taking.id); setTaking(null); } else onLost(e); }
  }
  function closeChallenge() { if (taking) dismissed.current.add(taking.id); setTaking(null); setDone(null); setAnswers(["", "", ""]); }
  const who = cast?.find((f) => f.id === near);

  return (
    <main className="relative flex h-full flex-col bg-[#f3d9ab]">
      <div ref={host} className="absolute inset-0" />
      <div className="pointer-events-none relative z-10 flex items-center gap-3 p-3">
        <button onClick={onLeave} className="pointer-events-auto rounded-full bg-white px-4 py-2 text-base font-semibold shadow-md">← Home</button>
        <h1 className="flex-1 rounded-full bg-white/80 px-4 py-2 text-lg font-semibold shadow-sm">Namma Bengaluru <span className="ml-2 text-sm font-medium text-[#6b5a35]">{snap ? `${snap.friends.length} friend${snap.friends.length === 1 ? "" : "s"} here` : ""}</span></h1>
        <button onClick={() => setSeeMe(!seeMe)} aria-pressed={seeMe} disabled={off}
          className="pointer-events-auto rounded-full bg-white px-4 py-2 text-base font-semibold shadow-md disabled:opacity-40">{seeMe ? "👀 Friends can see me" : "👻 Only I can see me"}</button>
      </div>
      {!webgl && <p role="alert" className="relative z-10 m-4 rounded-2xl bg-white p-4 font-semibold shadow-lg">This tablet can&apos;t draw the 3D street.</p>}
      {off && <p role="alert" className="pointer-events-none relative z-10 mx-4 rounded-2xl bg-white/95 p-3 text-center font-semibold shadow-lg">A grown-up needs to switch Namma Bengaluru on before friends can visit. You can still walk around and meet the neighbours!</p>}
      {mine && <p className="pointer-events-none relative z-10 mx-auto mt-2 rounded-2xl bg-white px-4 py-2 text-lg font-semibold shadow-lg">You: {mine}</p>}
      {note && <p role="status" className="pointer-events-none relative z-10 mx-auto mt-2 max-w-sm rounded-2xl bg-[#fff3c4] px-4 py-2 text-center text-base font-semibold shadow-lg">{note}</p>}
      {snap?.says.slice(-2).map((s, i) => <p key={i} className="pointer-events-none relative z-10 mx-auto mt-2 rounded-2xl bg-white px-4 py-2 text-lg font-semibold shadow-lg"><b>{s.nick}:</b> {s.text}</p>)}
      <div className="relative z-10 mt-auto space-y-2 p-3">
        {who && (
          <section className="mx-auto max-w-xl rounded-3xl bg-white/95 p-4 shadow-xl" aria-live="polite">
            <p className="text-xl font-semibold">{who.emoji} {who.name} <span className="text-sm font-medium text-[#6b5a35]">· {who.place}</span></p>
            <p className="mt-1 text-[15px]">{who.story}</p>
            <p className="mt-1 text-sm text-[#6b5a35]">Loves: {who.loves}. <i>A made-up friend, played by the app.</i></p>
          </section>
        )}
        {snap && (snap.nearby.length > 0 || snap.friends.length > 0) && (
          <div className="mx-auto flex max-w-xl flex-wrap justify-center gap-2" aria-label="People nearby">
            {snap.friends.map((f) => (
              <span key={f.id} className="flex items-center gap-2 rounded-full bg-white/95 py-1 pl-3 pr-1 text-sm font-semibold shadow-md">🤝 {f.nick}
                <button disabled={off} onClick={() => setPick({ id: f.id, nick: f.nick })} className="rounded-full bg-[#7b3fa0] px-3 py-1.5 text-white">Challenge</button></span>
            ))}
            {snap.nearby.map((f) => (
              <span key={f.id} className="flex items-center gap-2 rounded-full bg-white/95 py-1 pl-3 pr-1 text-sm font-semibold shadow-md">🙂 {f.nick}
                {f.asked ? <span className="rounded-full bg-black/5 px-3 py-1.5">Asked ✓</span>
                  : <button onClick={() => ask(f.id)} className="rounded-full bg-[#2f8f5b] px-3 py-1.5 text-white">Be friends?</button>}</span>
            ))}
          </div>
        )}
        <p className="pointer-events-none text-center text-xs font-semibold text-[#6b5a35]">Arrow keys or W A S D to walk · tap the street · drag to look around</p>
        <div className="flex gap-2 overflow-x-auto" role="group" aria-label="Say something">
          {(snap?.phrases ?? []).map((p) => (
            <button key={p.id} disabled={off} onClick={() => say(p.id, p.text)}
              className="shrink-0 rounded-full bg-white px-4 py-2.5 text-base font-semibold shadow-md ring-1 ring-black/5 active:scale-95 disabled:opacity-40">{p.text}</button>
          ))}
        </div>
      </div>
      {pick && snap && (
        <div role="dialog" aria-label="Send a challenge" className="absolute inset-0 z-20 grid place-items-center bg-black/30 p-4">
          <div className="w-full max-w-sm rounded-3xl bg-white p-5 shadow-2xl">
            <h2 className="text-xl font-semibold">Challenge {pick.nick}</h2>
            <p className="mt-1 text-sm text-[#6b5a35]">Three quick questions. Pick one:</p>
            <div className="mt-3 space-y-2">
              {snap.kinds.map((k) => (
                <div key={k.id} className="flex items-center justify-between gap-2 rounded-2xl bg-[#f7f0e0] p-2 pl-4"><b>{k.label}</b>
                  <span className="flex gap-1">{snap.levels.map((l) => <button key={l} onClick={() => give(k.id, l)} className="rounded-full bg-[#7b3fa0] px-3 py-2 text-sm font-semibold capitalize text-white">{l}</button>)}</span></div>
              ))}
            </div>
            <button onClick={() => setPick(null)} className="mt-3 w-full rounded-full bg-black/5 py-2.5 font-semibold">Not now</button>
          </div>
        </div>
      )}
      {taking && (
        <div role="dialog" aria-label="A challenge for you" className="absolute inset-0 z-20 grid place-items-center bg-black/30 p-4">
          <div className="w-full max-w-sm rounded-3xl bg-white p-5 shadow-2xl">
            <h2 className="text-xl font-semibold">{taking.nick} sent you: {taking.label}</h2>
            {done ? (
              <>
                <p className="mt-3 text-3xl font-bold">{done.score} of {done.of} {done.score === done.of ? "🎉" : "👏"}</p>
                <p className="mt-1 text-sm text-[#6b5a35]">Answers: {done.right.join(", ")}</p>
                <button onClick={closeChallenge} className="mt-4 w-full rounded-full bg-[#7b3fa0] py-3 font-semibold text-white">Done</button>
              </>
            ) : (
              <>
                <div className="mt-3 space-y-2">
                  {taking.questions.map((q, i) => (
                    <label key={i} className="flex items-center justify-between gap-3 rounded-2xl bg-[#f7f0e0] p-2 pl-4 text-lg font-semibold">{q} =
                      <input inputMode="numeric" pattern="[0-9]*" value={answers[i]} onChange={(e) => setAnswers((a) => a.map((v, j) => j === i ? e.target.value.replace(/[^0-9-]/g, "").slice(0, 6) : v))}
                        aria-label={`Answer ${i + 1}`} className="w-24 rounded-xl border border-black/10 bg-white px-3 py-2 text-right text-lg" /></label>
                  ))}
                </div>
                <div className="mt-4 flex gap-2">
                  <button onClick={closeChallenge} className="flex-1 rounded-full bg-black/5 py-3 font-semibold">Later</button>
                  <button onClick={submit} disabled={answers.some((a) => a === "")} className="flex-1 rounded-full bg-[#7b3fa0] py-3 font-semibold text-white disabled:opacity-40">Send answers</button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </main>
  );
}

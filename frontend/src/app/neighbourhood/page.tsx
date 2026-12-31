"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  ApiError, FARE_PLACES, finishFriendChat, getDuel, getRace, getScene, getShowdown, getToken, getWorld, kidBuddies, sayToFriend, startFriendChat,
  type ChatFinish, type FareKind, type FriendChatView, type DuelState, type KidBuddy, type RaceState, type Scene, type ShowdownState, type StreetFriend, type World,
} from "@/lib/api";
import { Neighbourhood3D, webglAvailable, type MetroStop, type RideInfo, type RideMode } from "@/lib/neighbourhood3d";
import { RideBanner, RideBar, StageChip } from "@/components/RideBar";
import { FareCard } from "@/components/FareCard";
import { MarketStall } from "@/components/MarketStall";
import { Avatar, avatarEmoji } from "@/components/Avatar";
import { DockPanel } from "@/components/DockPanel";
import { QuestDock } from "@/components/QuestDock";
import { RaceTrack } from "@/components/RaceTrack";
import { BuddyChallenge } from "@/components/BuddyChallenge";
import { SituationCard } from "@/components/SituationCard";
import { useJobs } from "@/hooks/useJobs";
import { useRecorder } from "@/hooks/useRecorder";
import { useClassmates, type SignalIn } from "@/hooks/useClassmates";
import { useAudioGuide } from "@/hooks/useAudioGuide";
import { HELP_TEXT, parseCommand, type Named } from "@/lib/streetCommands";

export default function NeighbourhoodPage() {
  const [childId, setChildId] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("child");
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the query string is only readable after mount
    setChildId(id && getToken("device") ? id : null);
  }, []);
  if (childId === undefined) return null;
  if (!childId) {
    return (
      <main className="mx-auto flex h-full max-w-md flex-col items-center justify-center gap-6 px-6 text-center">
        <p className="text-xl text-muted">Pick who you are on the home screen first.</p>
        <Link href="/" className="rounded-2xl bg-blue px-8 py-4 text-xl font-semibold text-white">Home</Link>
      </main>
    );
  }
  return <Street childId={childId} />;
}

/** Market Day is a place, not a friend. x is in the same 0-280 units as the friends. */
const MARKET_PLACE = { id: "market", name: "Market Day", emoji: "\u{1F9FA}", x: 4 };
const FALLBACK_STREETS = [{ name: "Market Street", from: 0, to: 100 }, { name: "Lake Road", from: 101, to: 190 }, { name: "School Lane", from: 191, to: 280 }];
const toUnits = (wx: number) => (wx - 8) / 1.05; // the 3D world's x back to street units

function Street({ childId }: { childId: string }) {
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<Neighbourhood3D | null>(null);
  const [world, setWorld] = useState<World | null>(null);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [near, setNear] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null); // a profile the child closed, until they walk away
  const [visible, setVisible] = useState(false);
  const [webgl, setWebgl] = useState(true);
  const [scene, setScene] = useState<{ scene: Scene; friend: StreetFriend; shown: number } | null>(null);
  const [chat, setChat] = useState<FriendChatView | null>(null);
  const [done, setDone] = useState<ChatFinish | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [marketOpen, setMarketOpen] = useState<null | "solo" | "showdown">(null);
  const [duelOpen, setDuelOpen] = useState<null | { buddyId: string | null }>(null); // the buddy challenge board
  const [raceOpen, setRaceOpen] = useState<null | { buddyId: string | null }>(null); // the buddy race track; buddyId is who a new race would be with
  const [showdown, setShowdown] = useState<ShowdownState | null>(null); // is a Street Showdown on at this child's school?
  const [mode, setModeState] = useState<RideMode>("walk"); // walking, cycling or in an auto: only this child's own view
  const [ride, setRide] = useState<RideInfo | null>(null); // set while on the metro
  const [stops, setStops] = useState<MetroStop[]>([]); // the metro stations, for the route strip
  const [stage, setStage] = useState<string | null>(null); // what getting on or off a vehicle or train is doing right now
  const [fare, setFare] = useState<{ kind: FareKind; to: string; go: () => void } | null>(null); // a fare question before a metro or auto ride
  const [rule, setRule] = useState<string | null>(null); // a rule of the road that just stopped or steered the child's vehicle
  const ruleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const showRule = useCallback((msg: string) => {
    setRule(msg);
    if (ruleTimer.current) clearTimeout(ruleTimer.current);
    ruleTimer.current = setTimeout(() => setRule(null), 3200);
  }, []);
  useEffect(() => () => { if (ruleTimer.current) clearTimeout(ruleTimer.current); }, []);
  const [lookAround, setLookAround] = useState(false); // standing still and looking from the child's own eyes
  const [tab, setTab] = useState<number | null>(null); // a street the child picked from the list; otherwise the one they are on
  const [here, setHere] = useState(0); // which street the child is on
  const hereRef = useRef(0);
  const dot = useRef<HTMLSpanElement>(null);
  const move = useRef<(x: number, z: number) => void>(() => {});
  const reachRef = useRef<(id: string) => void>(() => {}); // the street tells the jobs hook "I reached it" through these, because the hook is set up after the street
  const bearingRef = useRef<(deg: number | null) => void>(() => {});
  const worldRef = useRef<World | null>(null);

  const fail = useCallback((e: unknown) => setError(e instanceof ApiError ? { code: e.code, message: e.message } : { code: "NET", message: "Can't reach the server. Try again in a moment." }), []);

  useEffect(() => { getWorld(childId).then(setWorld).catch(fail); }, [childId, fail]);

  useEffect(() => { worldRef.current = world; });
  // The street is built once, when we first know who lives on it. A refresh of the world (after a chat) must not rebuild it,
  // or the child would be carried back to the start of a very long lane.
  const worldKey = world ? world.friends.map((f) => f.id).join(",") : "";
  const streets = world?.streets?.length ? world.streets : FALLBACK_STREETS;
  const streetsRef = useRef(streets);
  useEffect(() => { streetsRef.current = streets; });
  useEffect(() => {
    const world = worldRef.current;
    if (!world || !host.current) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- WebGL support can only be probed in the browser, after mount
    if (!webglAvailable()) { setWebgl(false); return; }
    let e: Neighbourhood3D | null = null;
    try {
      e = new Neighbourhood3D(host.current, world.friends.map((f) => ({ id: f.id, name: f.name, emoji: f.emoji, x: f.x, place: f.place, role: f.role, age: f.age, setting: f.setting })), {
        town: world.town ?? null,
        places: [MARKET_PLACE],
        onView: setLookAround,
        onRide: setRide,
        onStage: setStage,
        onRule: showRule,
        onMode: setModeState,
        onReach: (id) => reachRef.current(id),
        onBearing: (deg) => bearingRef.current(deg),
        onNear: (id) => { setNear(id); if (!id) setDismissed(null); },
        reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
        onMove: (x, z) => {
          move.current(x, z);
          const u = toUnits(x), list = streetsRef.current;
          const i = Math.max(0, list.findIndex((st, k) => u <= st.to || k === list.length - 1));
          if (i !== hereRef.current) { hereRef.current = i; setHere(i); setTab(null); }
          if (dot.current) dot.current.style.left = `${Math.min(100, Math.max(0, (u / 280) * 100))}%`;
        },
      });
      engine.current = e; setStops(e.metroStops());
    } catch { setWebgl(false); }
    return () => { e?.dispose(); engine.current = null; };
  }, [worldKey, showRule]);

  useEffect(() => { engine.current?.setVisibleToOthers(visible); }, [visible]);
  useEffect(() => { engine.current?.setMode(mode); }, [mode, worldKey]); // a rebuilt street keeps how the child was travelling
  const festivalLevel = world?.festival ?? 0;
  useEffect(() => { engine.current?.setFestival(festivalLevel); }, [festivalLevel, worldKey]);

  // Delivery jobs: a notification arrives, the child collects at one place and hands over at another, with something real-life on the way.
  const laneName = useCallback((wx: number) => {
    const u = toUnits(wx), list = streetsRef.current;
    return list.find((st) => u <= st.to)?.name ?? list[list.length - 1].name;
  }, []);
  const jobs = useJobs({
    childId, enabled: !!worldKey, paused: !!chat || !!scene || !!done || !!marketOpen || !!raceOpen || !!duelOpen, engine, engineKey: worldKey, town: world?.town ?? null, laneName,
  });
  useEffect(() => { reachRef.current = (id) => jobs.onReach.current(id); bearingRef.current = jobs.setBearing; });

  // Landmarks earned from the Street Quest stand on the street. While the "solved" card is up they wait, so the new one pops in where the child can see it.
  const [landmarkNote, setLandmarkNote] = useState<{ i: number; name: string; emoji: string } | null>(null);
  const questLandmarks = jobs.jobs?.quest?.landmarks;
  const landmarkTotal = questLandmarks ? questLandmarks.length : -1;
  const holdLandmarks = !!jobs.summary;
  useEffect(() => {
    if (landmarkTotal < 0 || holdLandmarks) return;
    const i = engine.current?.setLandmarks(landmarkTotal) ?? -1;
    if (i >= 0 && questLandmarks?.[i]) setLandmarkNote({ i, name: questLandmarks[i].name, emoji: questLandmarks[i].emoji });
  }, [landmarkTotal, holdLandmarks, worldKey]); // eslint-disable-line react-hooks/exhaustive-deps -- questLandmarks only supplies the name
  useEffect(() => {
    if (!landmarkNote) return;
    const t = window.setTimeout(() => setLandmarkNote(null), 12000);
    return () => window.clearTimeout(t);
  }, [landmarkNote]);

  // Is a showdown on at my school? Look every so often while walking, so the street can say so.
  const classmatesOn = !!world?.classmates?.enabled;
  useEffect(() => {
    if (!classmatesOn || marketOpen) return;
    let live = true;
    const look = () => getShowdown(childId).then((s) => { if (live) setShowdown(s); }).catch(() => {});
    look();
    const t = setInterval(look, 15000);
    return () => { live = false; clearInterval(t); };
  }, [classmatesOn, childId, marketOpen]);

  // Buddies (two children their parents paired): look every so often for one who is on the street, so the street can say so.
  const [buddies, setBuddies] = useState<KidBuddy[]>([]);
  useEffect(() => {
    if (!classmatesOn) return;
    let live = true;
    const look = () => kidBuddies(childId).then((r) => { if (live) setBuddies(r.buddies); }).catch(() => {});
    look();
    const t = setInterval(look, 4000);
    return () => { live = false; clearInterval(t); };
  }, [classmatesOn, childId]);
  const buddiesHere = buddies.filter((b) => b.here);

  // Is there a buddy race waiting for me, or one I left running? Look every few seconds while walking, so the street can say so.
  const [race, setRace] = useState<RaceState | null>(null);
  const hasBuddies = buddies.length > 0;
  useEffect(() => {
    if (!classmatesOn || !hasBuddies || raceOpen) return;
    let live = true;
    const look = () => getRace(childId).then((s) => { if (live) setRace(s); }).catch(() => {});
    look();
    const t = setInterval(look, 4000);
    return () => { live = false; clearInterval(t); };
  }, [classmatesOn, hasBuddies, childId, raceOpen]);

  // Is a buddy challenge waiting for me (an invitation, a card to read, a challenge to make or answer)? Look every little while, so the street can say so.
  const [duel, setDuel] = useState<DuelState | null>(null);
  useEffect(() => {
    if (!classmatesOn || !hasBuddies || duelOpen) return;
    let live = true;
    const look = () => getDuel(childId).then((s) => { if (live) setDuel(s); }).catch(() => {});
    look();
    const t = setInterval(look, 6000);
    return () => { live = false; clearInterval(t); };
  }, [classmatesOn, hasBuddies, childId, duelOpen]);
  const duelAsk = duel?.status === "lobby" && duel.role === "guest" ? `${duel.buddy?.nickname} has a challenge for you! Tap to join`
    : duel?.status === "running" && duel.phase && ["learn", "make", "answer"].includes(duel.phase) ? (duel.phase === "answer" ? `${duel.buddy?.nickname} sent you a challenge! Tap to answer` : "Your challenge is waiting. Tap to go back") : null;

  const raceAsk = race && (race.status === "running" || (race.status === "lobby" && race.role === "guest")) ? (race.status === "lobby" ? `${race.buddy?.nickname} wants to race! Tap to join` : "Your race is on. Tap to go back") : null;

  // Real classmates (only when a parent has switched it on): avatars and a made-up nickname, no chat.
  // Signals: a buddy taps one of a few fixed signals (a wave, "your turn"). A bubble floats over their head and a line of text says it too.
  const [heard, setHeard] = useState<{ nick: string; emoji: string; label: string } | null>(null);
  const [cooling, setCooling] = useState(false);
  const heardTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const classmates = useClassmates({
    childId, enabled: !!world?.classmates?.enabled, visible,
    onPlayers: useCallback((p) => engine.current?.setPlayers(p), []),
    onSignal: useCallback((sg: SignalIn) => {
      engine.current?.showSignal(sg.from, sg.emoji);
      setHeard({ nick: sg.nick, emoji: sg.emoji, label: sg.label });
      clearTimeout(heardTimer.current);
      heardTimer.current = setTimeout(() => setHeard(null), 4000);
    }, []),
  });
  useEffect(() => () => clearTimeout(heardTimer.current), []);
  const tapSignal = (code: string, emoji: string) => {
    if (cooling) return;
    classmates.sendSignal(code);
    engine.current?.showSignal("me", emoji);
    setCooling(true);
    setTimeout(() => setCooling(false), 2000);
  };
  const canSignal = buddiesHere.length > 0 && visible && !raceOpen && !duelOpen && classmates.status === "on" && classmates.signals.length > 0; // the race track has its own row of signals
  useEffect(() => { move.current = classmates.move; }, [classmates.move]);
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => { if (ev.key === "Escape") { if (scene) setScene(null); else if (near) setDismissed(near); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [near, scene]);

  const friend = world?.friends.find((f) => f.id === near) ?? null;
  const atMarket = near === MARKET_PLACE.id && !dismissed && !marketOpen;
  const showdownOn = showdown?.status === "running" && !marketOpen;
  const chatOpen = !!fare || !!chat || !!scene || !!done || !!marketOpen || !!raceOpen || !!duelOpen || !!jobs.modal || !!jobs.summary;
  // While a delivery is under way, friends the child walks past do not pop their profile over the street. At the destination the question opens instead.
  const profileShown = !!friend && !dismissed && !chatOpen && !(jobs.focus && !jobs.focus.stage.reached);
  const shown = tab ?? here;
  const street = streets[Math.min(shown, streets.length - 1)];
  const onStreet = world?.friends.filter((f) => f.x >= street.from && f.x <= street.to) ?? [];
  function goTo(i: number) { setTab(i); engine.current?.walkToStreetX(Math.max(0, streets[i].from + 6)); }
  const changeMode = (m: RideMode) => (m === "auto" && mode !== "auto" ? setFare({ kind: "auto", to: FARE_PLACES[(here + 1) % FARE_PLACES.length], go: () => setModeState("auto") }) : setModeState(m));

  // ── the street you can hear and talk to: directions and stories read aloud, a ping from where you are heading, a few spoken commands
  const audio = useAudioGuide({ target: jobs.focus && !jobs.focus.stage.reached && jobs.bearing !== null ? { distance: jobs.distance, bearing: jobs.bearing } : null, onHeard: (said) => runCommand(said) });
  const { say: sayIt, arrive: chimeIt, stamp: stampIt } = audio;
  function runCommand(said: string) {
    const names: Named[] = [...(world?.town?.places ?? []).map((p) => ({ id: p.id, name: p.name, kind: p.kind })), ...(world?.friends ?? []).map((f) => ({ id: `friend:${f.id}`, name: f.name, kind: "friend" }))];
    const cmd = parseCommand(said, names);
    const reply = (t: string) => { showRule(t); sayIt(t, { force: true }); };
    if (!cmd) return reply("I didn't catch that. Try: take me to the library.");
    switch (cmd.kind) {
      case "goto": {
        if (cmd.place.startsWith("friend:")) { engine.current?.walkToFriend(cmd.place.slice(7)); return reply(`OK, going to ${names.find((n) => n.id === cmd.place)?.name}.`); }
        const pl = world?.town?.places.find((p) => p.id === cmd.place);
        if (pl) { engine.current?.goTo({ x: pl.x, z: pl.z }); reply(`OK, going to ${pl.name}.`); }
        return;
      }
      case "where": return reply(jobs.focus && !jobs.focus.stage.reached ? `${jobs.focus.label}. ${jobs.guidance?.text ?? ""}` : `You are on ${street.name}. ${jobs.jobs?.quest?.status === "available" ? "Say start the quest for today's mystery." : ""}`);
      case "mode": changeMode(cmd.mode); return reply(cmd.mode === "auto" ? "Check the fare, then tap Go." : cmd.mode === "cycle" ? "Here is your cycle." : "On foot.");
      case "metro": return reply("Tap the Metro button, then choose where to go.");
      case "wave": {
        const sg = classmates.signals[0];
        if (sg && buddiesHere.length > 0 && visible) { tapSignal(sg.code, sg.emoji); return reply(`Waved to ${buddiesHere[0].nickname}.`); }
        return reply("No buddy is here right now.");
      }
      case "quest": void jobs.beginQuest(); return reply("Let me find today's mystery.");
      case "quiet": audio.quiet(); return;
      case "help": return reply(HELP_TEXT);
    }
  }
  const focusKey = jobs.focus ? `${jobs.focus.job.id}:${jobs.focus.stage.i}` : "";
  const dirKey = jobs.guidance ? jobs.guidance.text.replace(/\d+/g, "#") : "";
  const spoken = useRef({ focus: "", at: 0 });
  useEffect(() => {  // where to next, and the way, when either changes (the step counts changing every few seconds do not count)
    if (!jobs.focus || jobs.focus.stage.reached) return;
    const fresh = spoken.current.focus !== focusKey;
    if (fresh) { spoken.current = { focus: focusKey, at: Date.now() }; sayIt(jobs.focus.label); }
    else if (jobs.guidance) sayIt(jobs.guidance.text, { queue: Date.now() - spoken.current.at < 4000 });
  }, [focusKey, dirKey]); // eslint-disable-line react-hooks/exhaustive-deps -- spoken when the place or the turn changes, not on every render
  const arrivedKey = jobs.modal ? `${jobs.modal}:${focusKey}` : "";
  useEffect(() => {  // arriving: a chime, then the chapter of the story and the question, read out
    if (!arrivedKey || !jobs.active) return;
    chimeIt();
    const st = jobs.focus?.stage;
    if (jobs.modal === "visit" && jobs.active.challenge) {
      const c = jobs.active.challenge;
      sayIt(`${st?.story ?? ""} ${c.text}${c.options?.length ? ` The choices are: ${c.options.join(". ")}.` : ""}`);
    } else if (jobs.modal === "event" && jobs.active.situation) sayIt(`${jobs.active.situation.title}. ${jobs.active.situation.scene}`);
  }, [arrivedKey]); // eslint-disable-line react-hooks/exhaustive-deps -- once on arriving
  const offerKey = jobs.offer?.id ?? "";
  useEffect(() => { if (jobs.offer) sayIt(`${jobs.offer.quest ? "Today's mystery" : "New order"}: ${jobs.offer.title}. ${jobs.offer.page ? `It is about your page, ${jobs.offer.page.topic || jobs.offer.page.title}. ` : ""}${jobs.offer.story ?? ""}`); }, [offerKey]); // eslint-disable-line react-hooks/exhaustive-deps -- once when it arrives
  const stampedKey = jobs.summary && jobs.jobs?.quest?.status === "done" ? "quest-done" : "";
  useEffect(() => { if (stampedKey) { stampIt(); sayIt(jobs.jobs?.quest?.done?.outro ?? ""); } }, [stampedKey]); // eslint-disable-line react-hooks/exhaustive-deps -- once when the quest ends
  const hereCount = buddiesHere.length;
  const prevHere = useRef(0);
  useEffect(() => { if (hereCount > prevHere.current) sayIt(`${buddiesHere[0]?.nickname ?? "A buddy"} is here.`, { queue: true }); prevHere.current = hereCount; }, [hereCount]); // eslint-disable-line react-hooks/exhaustive-deps -- when a buddy arrives

  async function listenIn(f: StreetFriend) {
    setBusy("scene"); setError(null);
    try { setScene({ scene: await getScene(childId, f.id), friend: f, shown: 1 }); } catch (e) { fail(e); } finally { setBusy(null); }
  }
  async function startChat(f: StreetFriend) {
    setBusy("chat"); setError(null);
    try { setScene(null); setChat(await startFriendChat(childId, f.id, f.can)); setWorld(await getWorld(childId)); } catch (e) { fail(e); } finally { setBusy(null); }
  }
  async function finish() {
    if (!chat) return;
    setBusy("finish");
    try { setDone(await finishFriendChat(childId, chat.id)); setChat(null); setWorld(await getWorld(childId)); } catch (e) { fail(e); } finally { setBusy(null); }
  }

  const needsConsent = error?.code === "CONSENT_REQUIRED";
  const setPad = useCallback((dx: number, dz: number) => engine.current?.setPad(dx, dz), []);
  const setTurn = useCallback((dir: number) => engine.current?.setTurn(dir), []);
  const turn = (dir: number) => ({
    onPointerDown: () => setTurn(dir), onPointerUp: () => setTurn(0), onPointerLeave: () => setTurn(0), onPointerCancel: () => setTurn(0),
  });
  const pad = (dx: number, dz: number) => ({
    onPointerDown: () => setPad(dx, dz), onPointerUp: () => setPad(0, 0), onPointerLeave: () => setPad(0, 0), onPointerCancel: () => setPad(0, 0),
  });

  return (
    <main className="relative h-full overflow-hidden bg-[#f3d9ab]">
      <div ref={host} className="absolute inset-0" aria-hidden={!webgl} />

      {/* where we are */}
      <div className="pointer-events-none absolute top-4 left-4 -skew-x-6 rounded-md bg-[#1e1a28]/90 px-4 py-2 text-white shadow-lg">
        <p className="text-xs font-semibold tracking-[0.25em] opacity-70">{(world?.city ?? "Bengaluru").toUpperCase()}</p>
        <p className="text-2xl leading-none font-extrabold tracking-wide uppercase">{world ? streets[Math.min(here, streets.length - 1)].name : "Neighbourhood Lane"}</p>
        <p className="mt-1 text-[11px] font-semibold tracking-widest text-[#f6c63a] uppercase">{world?.street ?? "Neighbourhood Lane"} · {world?.note ?? "A made-up street"}</p>
      </div>
      {world && webgl && (
        <div className="pointer-events-none absolute top-[5.5rem] left-4 hidden w-56 sm:block" aria-hidden>
          <div className="relative h-2 rounded-full bg-white/70 shadow">
            {streets.map((st, i) => <span key={st.name} className={`absolute top-0 h-2 ${i === Math.min(here, streets.length - 1) ? "bg-[#f6a21e]" : "bg-[#1e1a28]/30"} ${i === 0 ? "rounded-l-full" : i === streets.length - 1 ? "rounded-r-full" : ""}`} style={{ left: `${(st.from / 280) * 100}%`, width: `${((st.to - st.from + 1) / 280) * 100}%` }} />)}
            <span ref={dot} className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full bg-[#1e1a28] ring-2 ring-white" style={{ left: "2%" }} />
          </div>
        </div>
      )}
      {/* me: my own profile, whether classmates can see me, and the way back. One small handle until the pointer comes to it. */}
      <div className={`absolute top-4 right-3 z-20 flex flex-row-reverse items-start gap-2 ${profileShown ? "sm:right-[calc(min(26rem,90vw)+1rem)]" : "sm:right-4"}`}>
      <DockPanel align="right" anchor="parent" icon={<span className="grid h-6 w-6 place-items-center rounded-full bg-[#e6ecf8] text-sm">{avatarEmoji(world?.me?.avatar ?? "star")}</span>}
        label={world?.me?.name ?? "Me"} dot={world?.classmates?.enabled ? visible : undefined} badge={buddiesHere.length > 0 ? `\u2605${buddiesHere.length}` : null}
        >
        <div className="space-y-3" style={{ minWidth: 0 }}>
          <div className="flex items-center gap-3">
            <Avatar name={world?.me?.avatar ?? "star"} size="lg" />
            <div className="min-w-0">
              <p className="truncate text-xl leading-tight font-extrabold">{world?.me?.name ?? "You"}</p>
              {world?.me?.grade && <p className="text-sm opacity-75">Class {world.me.grade}</p>}
            </div>
          </div>
          {world?.classmates?.enabled && world.me && (
            <p className="rounded-xl bg-white/10 px-3 py-2 text-sm leading-snug">
              Classmates see you as <b className="text-[#f6c63a]">{world.me.nickname}</b>. Your real name stays private.
            </p>
          )}
          <button onClick={() => setVisible(!visible)} aria-pressed={visible}
            className={`flex min-h-11 w-full items-center justify-between rounded-xl px-3 text-sm font-bold ${visible ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/15 text-white"}`}>
            <span>{visible ? (world?.classmates?.enabled ? "Visible to classmates" : "You are visible") : "You are invisible"}</span>
            <span aria-hidden className="text-xs opacity-70">{visible ? "tap to hide" : "tap to show"}</span>
          </button>
          {world?.classmates?.enabled && classmates.status === "on" && (
            <p className="text-sm" title="Real classmates who are visible right now">{"\u{1F465}"} Classmates here: <b>{classmates.count}</b>
              {buddiesHere.length > 0 && <span className="text-[#ffe9a8]"> · {"\u2605"} {buddiesHere.length === 1 ? `${buddiesHere[0].nickname} is here` : `${buddiesHere.length} buddies are here`}</span>}</p>
          )}
          <Link href={`/adventure?child=${childId}`} className="flex min-h-11 items-center justify-center rounded-xl bg-white/90 px-4 text-sm font-bold text-[#1e1a28]">{"\u2190"} Back to my adventure</Link>
        </div>
      </DockPanel>
      {world && !chatOpen && !raceOpen && !duelOpen && jobs.jobs?.quest && (
        <QuestDock quest={jobs.jobs.quest} busy={jobs.busy} deliveryUnderway={!!jobs.active && !jobs.active.quest} canStart={!jobs.active && (jobs.jobs.can_offer !== false || (!!jobs.offer && !jobs.offer.quest))} onStart={() => void jobs.beginQuest()} onVisit={(i) => engine.current?.walkToLandmark(i)} />
      )}
      {!chatOpen && !raceOpen && !duelOpen && (canSignal || !!raceAsk || !!duelAsk || showdownOn) && (
        <DockPanel align="right" anchor="parent" hint={false} attention={!!raceAsk || !!duelAsk || showdownOn} icon={raceAsk || duelAsk ? "\u{1F3AF}" : showdownOn ? "\u{1F3AA}" : "\u{1F44B}"}
          label={raceAsk || duelAsk || showdownOn ? "Invitations" : "Say hi"} badge={(raceAsk ? 1 : 0) + (duelAsk ? 1 : 0) + (showdownOn ? 1 : 0) || null}>
          <div className="space-y-2.5">
            {raceAsk && (
              <button onClick={() => setRaceOpen({ buddyId: buddies.find((b) => b.id === race?.buddy_id)?.id ?? null })} className="flex min-h-12 w-full items-center gap-2 rounded-xl bg-[#f6a21e] px-3 text-left text-sm font-extrabold text-[#3a2412]">
                <span aria-hidden className="text-xl">{"\u{1F3C1}"}</span>{raceAsk}
              </button>
            )}
            {duelAsk && (
              <button onClick={() => setDuelOpen({ buddyId: buddies.find((b) => b.id === duel?.buddy_id)?.id ?? null })} className="flex min-h-12 w-full items-center gap-2 rounded-xl bg-[#1f6f78] px-3 text-left text-sm font-extrabold text-white">
                <span aria-hidden className="text-xl">{"\u{1F3AF}"}</span>{duelAsk}
              </button>
            )}
            {showdownOn && (
              <button onClick={() => setMarketOpen("showdown")} className="flex min-h-12 w-full items-center gap-2 rounded-xl bg-[#f6c63a] px-3 text-left text-sm font-extrabold text-[#3a2412]">
                <span aria-hidden className="text-xl">{"\u{1F3AA}"}</span>Street Showdown is on! {showdown?.showdown?.players ?? 0} playing · tap to join
              </button>
            )}
            {canSignal && (
              <div>
                <p className="mb-1.5 text-xs font-bold tracking-wider opacity-70">SAY SOMETHING TO {buddiesHere[0].nickname.toUpperCase()}</p>
                <div className="grid grid-cols-4 gap-1.5" role="group" aria-label={`Say something to ${buddiesHere[0].nickname}`}>
                  {classmates.signals.map((sg) => (
                    <button key={sg.code} onClick={() => tapSignal(sg.code, sg.emoji)} disabled={cooling} aria-label={sg.label}
                      className="flex h-14 flex-col items-center justify-center rounded-xl bg-white/90 text-xl leading-none text-[#3a2412] active:scale-95 disabled:opacity-40">
                      <span aria-hidden>{sg.emoji}</span>
                      <span className="mt-0.5 text-[9px] font-bold leading-tight">{sg.label}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        </DockPanel>
      )}
      </div>


      {/* what a buddy just said (also read out for screen readers) */}
      <div role="status" aria-live="polite" className="pointer-events-none absolute bottom-14 left-1/2 z-30 w-max max-w-[calc(100%-2rem)] -translate-x-1/2 text-center sm:bottom-12">
        {heard && (
          <p className="rounded-2xl bg-[#7a4e0a]/95 px-4 py-2 text-base font-bold text-[#ffe9a8] shadow-lg">
            {"\u2605"} {heard.nick}: {heard.emoji} {heard.label}
          </p>
        )}
      </div>

      {ride && <RideBanner ride={ride} stops={stops} stage={stage} onSkip={() => engine.current?.skipTrip()} />}
      {stage && !ride && <StageChip text={stage} />}
      {rule && !ride && !stage && (
        <p role="status" className="pointer-events-none absolute left-1/2 top-24 z-20 flex max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-2 rounded-2xl bg-[#1e1a28]/92 px-4 py-2 text-sm font-bold text-white shadow-lg">
          <span aria-hidden className="text-base">🚦</span>{rule}
        </p>
      )}
      {landmarkNote && !jobs.summary && (
        <div role="status" className="absolute left-1/2 top-24 z-20 flex max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-3 rounded-2xl bg-[#1e1a28]/95 px-4 py-2.5 text-white shadow-lg">
          <span aria-hidden className="text-2xl">{landmarkNote.emoji}</span>
          <span className="text-sm leading-tight"><b className="block text-[#f6c63a]">New landmark!</b>{landmarkNote.name} is on the street now.</span>
          <button onClick={() => { const n = landmarkNote; setLandmarkNote(null); engine.current?.walkToLandmark(n.i); }} className="min-h-11 shrink-0 rounded-xl bg-[#f6c63a] px-3 text-sm font-extrabold text-[#3a2412]">Take me there</button>
        </div>
      )}
      {fare && <FareCard key={`${fare.kind}:${fare.to}`} childId={childId} kind={fare.kind} to={fare.to} onGo={() => { const f = fare; setFare(null); f.go(); }} onCancel={() => setFare(null)} />}

      {/* honest label, always on screen */}
      <p className="pointer-events-none absolute bottom-3 left-1/2 w-[calc(100%-6rem)] max-w-md -translate-x-1/2 rounded-2xl bg-[#1e1a28]/85 px-4 py-1.5 text-center text-xs font-semibold text-white sm:w-auto sm:max-w-none sm:rounded-full">
        Everyone you meet here is a pretend friend, played by AI. Not a real child.
      </p>

      {!world && !error && <p className="absolute inset-0 grid place-items-center text-xl font-semibold text-[#3a2412]">Painting the street…</p>}
      {needsConsent && (
        <div className="absolute inset-0 grid place-items-center bg-[#1e1a28]/60 p-6">
          <div className="max-w-md rounded-3xl bg-card p-6 text-center">
            <p className="text-xl">{error?.message}</p>
            <Link href="/parent" className="mt-4 inline-block rounded-2xl bg-blue px-6 py-3 text-lg font-semibold text-white">A grown-up: open the Parent page</Link>
          </div>
        </div>
      )}
      {error && !needsConsent && <p role="alert" className="absolute top-24 left-1/2 -translate-x-1/2 rounded-2xl bg-check-bg px-4 py-3 text-check shadow">{error.message}</p>}

      {/* walking help */}
      {world && webgl && !chatOpen && (
        <>
          <RideBar engine={engine} mode={mode} ride={ride} busy={!!stage} onMode={changeMode}
            onMetro={(i, name) => setFare({ kind: "metro", to: name, go: () => engine.current?.rideMetro(i) })} />
          {audio.settings.mic && audio.supports.mic && (
            <button onClick={audio.listen} aria-label={audio.listening ? "Listening" : "Speak a command"} aria-pressed={audio.listening}
              className={`absolute bottom-14 left-[9.6rem] z-20 grid h-11 w-11 place-items-center rounded-full text-xl shadow-lg ring-1 ring-black/10 sm:bottom-12 ${audio.listening ? "bg-[#d94a3a] text-white motion-safe:animate-pulse" : "bg-white/95 text-[#1e1a28]"}`}>
              <span aria-hidden>{"\u{1F3A4}"}</span>
            </button>
          )}
          <DockPanel up hint={false} icon={"\u{1F441}"} label="View & help" className="absolute bottom-14 left-3 sm:bottom-12">
            <div className="space-y-3">
              <div role="group" aria-label="Look around" className="flex flex-wrap items-center gap-1.5">
                <button aria-label="Turn the view left" title="Turn left (Q)" {...turn(1)} className="h-11 w-11 rounded-xl bg-white/90 text-xl font-bold text-[#1e1a28] shadow">↶</button>
                <button aria-label="Turn the view right" title="Turn right (E)" {...turn(-1)} className="h-11 w-11 rounded-xl bg-white/90 text-xl font-bold text-[#1e1a28] shadow">↷</button>
                <button aria-pressed={lookAround} title="Stand still and look around from your own eyes (L)" onClick={() => setLookAround(engine.current?.toggleLookAround() ?? false)}
                  className={`h-11 rounded-xl px-3 text-sm font-bold shadow ${lookAround ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/90 text-[#1e1a28]"}`}><span aria-hidden>{"\u{1F441}"}</span> {lookAround ? "Looking around" : "Look around"}</button>
                <button aria-label="Straighten the view" title="Reset the view (R)" onClick={() => engine.current?.resetView()} className="h-11 w-11 rounded-xl bg-white/90 text-lg font-bold text-[#1e1a28] shadow">⌖</button>
              </div>
              <div role="group" aria-label="Sound" className="space-y-1.5">
                <p className="text-xs font-bold tracking-wider opacity-70">SOUND</p>
                <button role="switch" aria-checked={audio.settings.voice} disabled={!audio.supports.speech} onClick={() => { audio.update({ voice: !audio.settings.voice }); if (!audio.settings.voice) setTimeout(() => sayIt("Voice guide on. I will read out directions and stories.", { force: true }), 50); }}
                  className={`flex min-h-11 w-full items-center justify-between rounded-xl px-3 text-sm font-bold disabled:opacity-40 ${audio.settings.voice ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/15"}`}>
                  <span><span aria-hidden>{"\u{1F50A}"}</span> Voice guide</span><span className="text-xs">{audio.supports.speech ? (audio.settings.voice ? "on" : "off") : "not on this device"}</span>
                </button>
                <button role="switch" aria-checked={audio.settings.cues} onClick={() => audio.update({ cues: !audio.settings.cues })}
                  className={`flex min-h-11 w-full items-center justify-between rounded-xl px-3 text-sm font-bold ${audio.settings.cues ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/15"}`}>
                  <span><span aria-hidden>{"\u{1F514}"}</span> Sound cues</span><span className="text-xs">{audio.settings.cues ? "on" : "off"}</span>
                </button>
                <button role="switch" aria-checked={audio.settings.mic} disabled={!audio.supports.mic} onClick={() => audio.update({ mic: !audio.settings.mic })}
                  className={`flex min-h-11 w-full items-center justify-between rounded-xl px-3 text-sm font-bold disabled:opacity-40 ${audio.settings.mic ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/15"}`}>
                  <span><span aria-hidden>{"\u{1F3A4}"}</span> Voice commands</span><span className="text-xs">{audio.supports.mic ? (audio.settings.mic ? "on" : "off") : "not on this device"}</span>
                </button>
                {audio.settings.mic && <p className="text-xs leading-snug opacity-80">Tap the microphone, then say something like &ldquo;take me to the library&rdquo;. Your browser&apos;s own speech service listens, so a grown-up should say yes before this is on.</p>}
                {audio.settings.cues && <p className="text-xs leading-snug opacity-80">While you head for a place you will hear a ping: quicker as you get closer, and from the side it is on.</p>}
              </div>
              <p className="text-sm leading-snug opacity-90">
                Walk with the arrow keys or WASD, or tap the street. <b>Drag</b> to look around (Q and E turn, L looks from your eyes, R resets). You arrive <b>invisible</b>: you can listen in first.
              </p>
            </div>
          </DockPanel>
          <div className="absolute right-4 bottom-16 grid grid-cols-3 gap-1.5 sm:hidden" style={{ right: profileShown ? "calc(min(26rem, 90vw) + 0.5rem)" : undefined }}>
            <span />
            <button aria-label="Walk up" {...pad(0, -1)} className="h-12 w-12 rounded-xl bg-white/85 text-xl shadow">↑</button>
            <span />
            <button aria-label="Walk left" {...pad(-1, 0)} className="h-12 w-12 rounded-xl bg-white/85 text-xl shadow">←</button>
            <button aria-label="Walk down" {...pad(0, 1)} className="h-12 w-12 rounded-xl bg-white/85 text-xl shadow">↓</button>
            <button aria-label="Walk right" {...pad(1, 0)} className="h-12 w-12 rounded-xl bg-white/85 text-xl shadow">→</button>
          </div>
        </>
      )}

      {/* the streets, then the people and places on the one you are looking at: the way to get anywhere without a keyboard, and the whole screen when 3D is not available */}
      {world && !chatOpen && (
        webgl ? (
          <DockPanel hint={false} icon={"\u{1F5FA}"} label="Streets & people" badge={buddiesHere.length > 0 ? `\u2605${buddiesHere.length}` : null} className="absolute top-[5.4rem] left-3 sm:top-[7.2rem] sm:left-4">
            <nav aria-label="Streets, friends and places" className="flex flex-col gap-2">
          <div role="tablist" aria-label="Streets" className="flex shrink-0 flex-col gap-1.5">
            {streets.map((st, i) => (
              <button key={st.name} role="tab" aria-selected={i === shown} onClick={() => (webgl ? goTo(i) : setTab(i))}
                className={`rounded-xl px-3 py-1.5 text-left text-sm font-bold shadow ${i === shown ? "bg-[#1e1a28] text-[#f6c63a]" : "bg-white/85 text-[#1e1a28]"}`}>{st.name}</button>
            ))}
          </div>
          <div className="flex flex-col gap-1.5">
            {shown === 0 && (
              <button onClick={() => (webgl ? engine.current?.walkToPlace(MARKET_PLACE.id) : setNear(MARKET_PLACE.id))}
                className={`flex w-full shrink-0 items-center gap-2 rounded-xl px-3 py-1.5 text-left text-sm font-semibold shadow ${near === MARKET_PLACE.id ? "bg-[#f6c63a] text-[#3a2412]" : "bg-[#f6c63a]/90 text-[#3a2412]"}`}>
                <span className="text-lg" aria-hidden>{MARKET_PLACE.emoji}</span>
                <span className="min-w-0"><span className="block truncate">Market Day</span><span className="block truncate text-xs font-normal opacity-70">Your stall · a game</span></span>
              </button>
            )}
            {world?.classmates?.enabled && buddies.length > 0 && (
              <div role="group" aria-label="Your buddies" className="flex shrink-0 flex-col gap-1.5">
                {buddies.map((b) => (
                  <div key={b.id} className={`flex shrink-0 flex-col gap-1.5 rounded-xl p-2 shadow ${b.here ? "bg-[#1f6f78] text-white" : "bg-white/85 text-[#1e1a28]"}`}>
                    <div className="flex items-center gap-2">
                      <Avatar name={b.avatar} size="sm" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-extrabold">{b.nickname}</span>
                        <span className="block truncate text-xs font-semibold opacity-80">{b.here ? "Your buddy · here now" : "Your buddy · not on the street"}</span>
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {b.here && <button onClick={() => { if (!engine.current?.walkToPlayer(b.nickname)) showRule(`${b.nickname} is not on the street right now.`); }} className="min-h-9 flex-1 rounded-lg bg-white/90 px-2 text-xs font-bold text-[#1e1a28]">{"\u{1F4CD}"} Find</button>}
                      <button onClick={() => setDuelOpen({ buddyId: b.id })} className={`min-h-9 flex-1 rounded-lg px-2 text-xs font-bold ${b.here ? "bg-[#f6c63a] text-[#3a2412]" : "bg-[#1f6f78] text-white"}`}>{"\u{1F3AF}"} Challenge</button>
                      {b.here && <button onClick={() => setRaceOpen({ buddyId: b.id })} className="min-h-9 flex-1 rounded-lg bg-[#f6a21e] px-2 text-xs font-bold text-[#3a2412]">{"\u{1F3C1}"} Race</button>}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {onStreet.map((f) => (
              <button key={f.id} onClick={() => (webgl ? engine.current?.walkToFriend(f.id) : setNear(f.id))}
                className={`flex w-full shrink-0 items-center gap-2 rounded-xl px-3 py-1.5 text-left text-sm font-semibold shadow ${near === f.id ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/85 text-[#1e1a28]"}`}>
                <span className="text-lg" aria-hidden>{f.emoji}</span>
                <span className="min-w-0"><span className="block truncate">{f.name}</span><span className="block truncate text-xs font-normal opacity-70">{f.place}</span></span>
              </button>
            ))}
          </div>
            </nav>
          </DockPanel>
        ) : (
          <nav aria-label="Streets, friends and places" className="mx-auto flex h-full max-w-xl flex-col gap-3 overflow-y-auto p-6 pt-28">
          <div role="tablist" aria-label="Streets" className="flex shrink-0 flex-col gap-1.5">
            {streets.map((st, i) => (
              <button key={st.name} role="tab" aria-selected={i === shown} onClick={() => (webgl ? goTo(i) : setTab(i))}
                className={`rounded-xl px-3 py-1.5 text-left text-sm font-bold shadow ${i === shown ? "bg-[#1e1a28] text-[#f6c63a]" : "bg-white/85 text-[#1e1a28]"}`}>{st.name}</button>
            ))}
          </div>
          <div className="flex flex-col gap-1.5">
            {shown === 0 && (
              <button onClick={() => (webgl ? engine.current?.walkToPlace(MARKET_PLACE.id) : setNear(MARKET_PLACE.id))}
                className={`flex w-full shrink-0 items-center gap-2 rounded-xl px-3 py-1.5 text-left text-sm font-semibold shadow ${near === MARKET_PLACE.id ? "bg-[#f6c63a] text-[#3a2412]" : "bg-[#f6c63a]/90 text-[#3a2412]"}`}>
                <span className="text-lg" aria-hidden>{MARKET_PLACE.emoji}</span>
                <span className="min-w-0"><span className="block truncate">Market Day</span><span className="block truncate text-xs font-normal opacity-70">Your stall · a game</span></span>
              </button>
            )}
            {world?.classmates?.enabled && buddies.length > 0 && (
              <div role="group" aria-label="Your buddies" className="flex shrink-0 flex-col gap-1.5">
                {buddies.map((b) => (
                  <div key={b.id} className={`flex shrink-0 flex-col gap-1.5 rounded-xl p-2 shadow ${b.here ? "bg-[#1f6f78] text-white" : "bg-white/85 text-[#1e1a28]"}`}>
                    <div className="flex items-center gap-2">
                      <Avatar name={b.avatar} size="sm" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-extrabold">{b.nickname}</span>
                        <span className="block truncate text-xs font-semibold opacity-80">{b.here ? "Your buddy · here now" : "Your buddy · not on the street"}</span>
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {b.here && <button onClick={() => { if (!engine.current?.walkToPlayer(b.nickname)) showRule(`${b.nickname} is not on the street right now.`); }} className="min-h-9 flex-1 rounded-lg bg-white/90 px-2 text-xs font-bold text-[#1e1a28]">{"\u{1F4CD}"} Find</button>}
                      <button onClick={() => setDuelOpen({ buddyId: b.id })} className={`min-h-9 flex-1 rounded-lg px-2 text-xs font-bold ${b.here ? "bg-[#f6c63a] text-[#3a2412]" : "bg-[#1f6f78] text-white"}`}>{"\u{1F3AF}"} Challenge</button>
                      {b.here && <button onClick={() => setRaceOpen({ buddyId: b.id })} className="min-h-9 flex-1 rounded-lg bg-[#f6a21e] px-2 text-xs font-bold text-[#3a2412]">{"\u{1F3C1}"} Race</button>}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {onStreet.map((f) => (
              <button key={f.id} onClick={() => (webgl ? engine.current?.walkToFriend(f.id) : setNear(f.id))}
                className={`flex w-full shrink-0 items-center gap-2 rounded-xl px-3 py-1.5 text-left text-sm font-semibold shadow ${near === f.id ? "bg-[#f6c63a] text-[#3a2412]" : "bg-white/85 text-[#1e1a28]"}`}>
                <span className="text-lg" aria-hidden>{f.emoji}</span>
                <span className="min-w-0"><span className="block truncate">{f.name}</span><span className="block truncate text-xs font-normal opacity-70">{f.place}</span></span>
              </button>
            ))}
          </div>
          </nav>
        )
      )}

      {/* the market stall: a game where customers bring maths orders */}
      {atMarket && (
        <aside className="absolute top-0 right-0 bottom-0 flex w-[min(26rem,90vw)] flex-col gap-3 overflow-y-auto border-t-4 border-[#f6c63a] bg-[#1e1a28] p-6 text-white shadow-2xl" aria-label="Market Day">
          <div className="flex items-start justify-between">
            <span className="-skew-x-6 bg-[#f6c63a] px-2 py-0.5 text-[11px] font-extrabold tracking-[0.2em] text-[#3a2412]">YOUR STALL</span>
            <button onClick={() => setDismissed(MARKET_PLACE.id)} className="rounded-md bg-[#fbf3e6] px-2 py-1 text-xs font-bold text-[#1e1a28]">ESC</button>
          </div>
          <h2 className="text-5xl leading-none font-extrabold tracking-wide uppercase">🧺 Market Day</h2>
          <p className="text-lg leading-relaxed">Customers are queuing at your stall. Work out what each one needs, serve them, and earn tips. The more you serve, the bigger your stall grows.</p>
          <p className="text-sm opacity-80">Stuck? A hint is always one tap away, and there is no rush. Or find an order to deliver: collect it at a shop, then take it across town.</p>
          <div className="mt-auto space-y-2">
            <button onClick={() => { void jobs.requestOffer(); setDismissed(MARKET_PLACE.id); }} disabled={!!jobs.active || !!jobs.offer || jobs.jobs?.can_offer === false || jobs.busy}
              className="w-full rounded-lg border-2 border-[#4fe3a1] px-4 py-3 text-lg font-bold tracking-wide text-[#4fe3a1] uppercase disabled:opacity-50">
              {jobs.active ? "A delivery is under way" : jobs.offer ? "An order is waiting for you" : jobs.jobs?.can_offer === false ? "Today's deliveries are done" : "🔔 Find an order to deliver"}
            </button>
            <button onClick={() => setMarketOpen("solo")} className="w-full -skew-x-3 bg-[#f6a21e] px-4 py-4 text-xl font-extrabold tracking-wide text-[#3a2412] uppercase">Open the stall</button>
            <p className="text-xs opacity-70">The customers are made up for this game. They are not real people.</p>
          </div>
        </aside>
      )}
      {marketOpen && <MarketStall key={marketOpen} childId={childId} mode={marketOpen} onClose={() => { setMarketOpen(null); getWorld(childId).then(setWorld).catch(() => {}); }} />}

      {/* a stage of a delivery: the question at the shop or the door, or the real-life moment on the way */}
      {jobs.modal === "visit" && jobs.active?.challenge && jobs.focus && (
        <MarketStall key={`${jobs.active.id}:${jobs.focus.stage.i}`} childId={childId} mode="job" onClose={jobs.closeModal} onJobDone={() => void jobs.stageDone()}
          job={{ order: jobs.active.challenge, emoji: jobs.focus.stage.place?.emoji ?? jobs.active.emoji, story: jobs.focus.stage.story ?? null,
            onRead: () => { const c = jobs.active!.challenge!; sayIt(`${jobs.focus?.stage.story ?? ""} ${c.text}${c.options?.length ? ` The choices are: ${c.options.join(". ")}.` : ""}`, { force: true }); },
            title: jobs.focus.stage.label ?? (jobs.focus.stage.role === "pickup" ? "Collect the order" : "Hand it over"),
            subtitle: jobs.focus.stage.place ? `${jobs.focus.stage.place.name} · ${jobs.focus.stage.place.street_name}` : (jobs.focus.stage.at?.name ?? jobs.active.title) }} />
      )}
      {jobs.modal === "event" && jobs.active?.situation && jobs.focus && (
        <SituationCard key={`${jobs.active.id}:${jobs.focus.stage.i}`} childId={childId} jobId={jobs.active.id} stage={jobs.focus.stage.i} situation={jobs.active.situation}
          onDone={(st) => { jobs.apply(st); jobs.reopen(); }} onClose={jobs.closeModal} />
      )}
      {jobs.summary && (
        <div className="absolute inset-0 z-20 grid place-items-center bg-[#1e1a28]/75 p-4" role="dialog" aria-label="Delivered">
          <div className="w-full max-w-md space-y-3 rounded-3xl bg-card p-6 text-center shadow-2xl">
            <p className="text-6xl motion-safe:animate-bounce" aria-hidden>{jobs.summary.emoji}</p>
            <h2 className="text-3xl font-semibold">{jobs.jobs?.quest?.status === "done" ? "Mystery solved!" : "Delivered!"}</h2>
            {jobs.jobs?.quest?.status === "done" && jobs.jobs.quest.done?.outro && <p className="rounded-2xl bg-paper px-4 py-3 text-lg leading-snug">{jobs.jobs.quest.done.outro}</p>}
            {jobs.jobs?.quest?.status === "done" && (
              <p className="text-lg font-semibold text-[#8a5a00]">{"\u{1F3C5}"} Stamp {jobs.jobs.quest.stamps}{jobs.jobs.quest.next ? ` · ${jobs.jobs.quest.next.need} to go for ${jobs.jobs.quest.next.name}` : ""}</p>
            )}
            {jobs.jobs?.quest?.status === "done" && jobs.jobs.quest.stamps > 0 && jobs.jobs.quest.stamps % jobs.jobs.quest.per_landmark === 0 && jobs.jobs.quest.landmarks[jobs.jobs.quest.stamps / jobs.jobs.quest.per_landmark - 1] && (
              <p className="rounded-2xl bg-[#f6c63a]/30 px-4 py-2 text-lg font-bold">{jobs.jobs.quest.landmarks[jobs.jobs.quest.stamps / jobs.jobs.quest.per_landmark - 1].emoji} You opened {jobs.jobs.quest.landmarks[jobs.jobs.quest.stamps / jobs.jobs.quest.per_landmark - 1].name}!</p>
            )}
            <p className="text-xl">{jobs.summary.title} done. <b className="text-[#8a5a00]">🪙 +{jobs.summary.tip} {jobs.summary.tip === 1 ? "tip" : "tips"}</b></p>
            <p className="text-muted">{jobs.jobs?.today.delivered ?? 0} delivered today · 🪙 {jobs.jobs?.today.tips ?? 0}</p>
            <button onClick={() => { jobs.clearSummary(); if (jobs.jobs?.can_offer) void jobs.requestOffer(); }} disabled={jobs.jobs?.can_offer === false} className="h-14 w-full rounded-2xl bg-[#f6a21e] text-xl font-extrabold text-[#3a2412] disabled:opacity-50">{jobs.jobs?.can_offer === false ? "That's all for today" : "Find another order"}</button>
            <button onClick={jobs.clearSummary} className="h-12 w-full rounded-2xl font-semibold text-muted underline">Back to the street</button>
          </div>
        </div>
      )}

      {/* the notification: a new order */}
      {jobs.offer && !chatOpen && (
        <div role="alertdialog" aria-label={jobs.offer.quest ? "Today's mystery" : "New order"} className="absolute top-[19rem] right-3 left-3 rounded-2xl bg-[#1e1a28] px-4 py-3 text-white shadow-xl ring-2 ring-[#f6c63a] sm:top-[4.6rem] sm:right-auto sm:left-1/2 sm:max-w-md sm:-translate-x-1/2">
          <p className="text-xs font-extrabold tracking-[0.2em] text-[#f6c63a] uppercase">{jobs.offer.quest ? "🔎 Today's mystery" : "🔔 New order"}</p>
          <p className="mt-0.5 text-lg leading-snug font-bold">{jobs.offer.emoji} {jobs.offer.title}{jobs.offer.quest ? "" : `: ${jobs.offer.item}`}</p>
          {jobs.offer.page && <p className="mt-1 inline-block rounded-full bg-[#f6c63a]/20 px-3 py-1 text-sm font-bold text-[#f6c63a]">{"\u{1F4C4}"} About your page: {jobs.offer.page.topic || jobs.offer.page.title}</p>}
          {jobs.offer.story && <p className="mt-0.5 text-sm">{jobs.offer.story}</p>}
          {jobs.offer.mission ? (
            <ol className="mt-1 list-inside list-decimal text-sm">{jobs.offer.stages.map((st) => <li key={st.i}>{st.label}{st.place ? <> · <b>{st.place.name}</b></> : null}</li>)}</ol>
          ) : (
            <p className="mt-0.5 text-sm">Collect at <b>{jobs.offer.stages[0].place?.name}</b> ({jobs.offer.stages[0].place?.street_name}), then deliver to <b>{jobs.offer.stages[jobs.offer.stages.length - 1].place?.name}</b> ({jobs.offer.stages[jobs.offer.stages.length - 1].place?.street_name}).</p>
          )}
          <p className="mt-1 text-sm opacity-80">About {jobs.offer.steps} steps · up to {jobs.offer.tips_up_to} tips</p>
          <div className="mt-2 flex gap-2">
            <button onClick={() => void jobs.accept()} disabled={jobs.busy} className="rounded-xl bg-[#f6a21e] px-4 py-2 text-base font-extrabold text-[#3a2412] disabled:opacity-50">{jobs.offer.quest ? "Start the mystery" : "Accept"}</button>
            <button onClick={() => void jobs.decline()} className="rounded-xl px-3 py-2 text-sm font-semibold underline">Not now</button>
          </div>
        </div>
      )}

      {/* on a delivery: where to next, the way in words, and an arrow */}
      {jobs.focus && !chatOpen && (
        <div role="status" className="absolute top-[19rem] right-3 left-3 rounded-2xl bg-[#2f7a4a] px-4 py-3 text-white shadow-lg sm:top-[4.6rem] sm:right-auto sm:left-1/2 sm:max-w-md sm:-translate-x-1/2">
          <p className="text-xs font-extrabold tracking-[0.2em] uppercase opacity-80">{jobs.focus.job.emoji} {jobs.focus.job.title} · step {jobs.focus.n} of {jobs.focus.job.stages.length}</p>
          <p className="mt-0.5 text-lg leading-snug font-bold">{jobs.focus.label}</p>
          {jobs.focus.stage.reached ? (
            <button onClick={jobs.reopen} className="mt-2 rounded-xl bg-white px-3 py-1.5 text-sm font-bold text-[#1e3a28]">{jobs.focus.stage.type === "event" ? "See what's happening" : "Answer now"}</button>
          ) : (
            <>
              <div className="mt-1 flex items-center gap-3">
                {jobs.bearing !== null && <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-white/20 text-2xl" aria-hidden><span style={{ display: "inline-block", transform: `rotate(${jobs.bearing}deg)`, transition: "transform .15s" }}>⬆</span></span>}
                <p className="text-sm font-semibold" aria-live="polite">{jobs.guidance?.text ?? "Look for the beacon."}{jobs.guidance && jobs.guidance.total > jobs.guidance.steps ? ` (${jobs.guidance.total} steps in all)` : ""}</p>
              </div>
              <div className="mt-2 flex gap-2">
                {webgl && <button onClick={jobs.walkThere} className="rounded-xl bg-white px-3 py-1.5 text-sm font-bold text-[#1e3a28]">Take me there</button>}
                <button onClick={() => void jobs.abandon()} className="rounded-xl px-3 py-1.5 text-sm font-semibold underline">Give up</button>
              </div>
            </>
          )}
        </div>
      )}
      {duelOpen && <BuddyChallenge childId={childId} buddyId={duelOpen.buddyId} onClose={() => setDuelOpen(null)} />}
      {raceOpen && (
        <RaceTrack childId={childId} buddyId={raceOpen.buddyId} signals={classmates.signals} signalCooling={cooling} heard={heard}
          onSignal={tapSignal} onClose={() => { setRaceOpen(null); getWorld(childId).then(setWorld).catch(() => {}); }} />
      )}

      {/* the profile that slides in when you reach someone */}
      {profileShown && friend && (
        <aside className="absolute top-0 right-0 bottom-0 flex w-[min(26rem,90vw)] flex-col gap-3 overflow-y-auto border-t-4 border-[#f2622a] bg-[#1e1a28] p-6 text-white shadow-2xl" aria-label={`${friend.name}'s profile`}>
          <div className="flex items-start justify-between">
            <span className="-skew-x-6 bg-[#f6a21e] px-2 py-0.5 text-[11px] font-extrabold tracking-[0.2em] text-[#3a2412]">PROFILE</span>
            <button onClick={() => setDismissed(friend.id)} className="rounded-md bg-[#fbf3e6] px-2 py-1 text-xs font-bold text-[#1e1a28]">ESC</button>
          </div>
          <h2 className="text-5xl leading-none font-extrabold tracking-wide uppercase">{friend.emoji} {friend.name}</h2>
          <p className="text-lg font-semibold">Age {friend.age} · {friend.grade === 0 ? "UKG" : `Grade ${friend.grade}`}</p>
          <p className="text-sm opacity-80">📍 {friend.place}, {friend.home}</p>
          <p className="w-fit rounded border border-[#4fe3a1] px-2 py-0.5 text-xs font-bold tracking-widest text-[#4fe3a1]">PRETEND FRIEND · PLAYED BY AI</p>
          <p className="text-base leading-relaxed">{friend.story}</p>
          <p className="text-sm"><span className="font-bold tracking-widest text-[#f6a21e]">LOVES</span><br />{friend.loves}</p>
          {friend.role === "junior" && world?.lesson_today?.available && (
            <p className="rounded-lg border border-[#f6c63a] bg-[#f6c63a]/10 px-3 py-2 text-sm"><span className="font-bold tracking-widest text-[#f6c63a]">TODAY</span><br />
              {friend.name} wants to hear what you learned about <b>{world.lesson_today.title}</b>.</p>
          )}
          <p className="text-sm"><span className="font-bold tracking-widest text-[#f6a21e]">PLAYS AS</span><br />
            <span className="mr-2 inline-block h-2.5 w-2.5 bg-[#f2622a]" />{friend.role === "senior" ? "The big kid: you can ask me things" : "The little kid: I ask, you help me understand"}</p>
          <div className="mt-auto space-y-2">
            <button onClick={() => void listenIn(friend)} disabled={busy !== null}
              className="w-full rounded-lg border-2 border-white/30 px-4 py-3 text-lg font-bold tracking-wide uppercase disabled:opacity-50">
              {busy === "scene" ? "Getting a scene…" : "Listen in first"}
            </button>
            {!visible ? (
              <button onClick={() => setVisible(true)} className="w-full -skew-x-3 bg-[#f6a21e] px-4 py-4 text-xl font-extrabold tracking-wide text-[#3a2412] uppercase">Become visible to chat</button>
            ) : (
              <button onClick={() => void startChat(friend)} disabled={busy !== null || (world?.chats_left ?? 0) === 0}
                className="w-full -skew-x-3 bg-[#f6a21e] px-4 py-4 text-xl font-extrabold tracking-wide text-[#3a2412] uppercase disabled:opacity-50">
                {busy === "chat" ? "…" : friend.can === "ask" ? `Ask ${friend.name} a question` : `Help ${friend.name} understand`}
              </button>
            )}
            <p className="text-xs opacity-70">{(world?.chats_left ?? 0) === 0 ? "That's plenty of chats for today. Come back tomorrow!" : `You can have ${world?.chats_left} more ${world?.chats_left === 1 ? "chat" : "chats"} today.`} You never need to share your name or where you live.</p>
          </div>
        </aside>
      )}

      {scene && <SceneModal data={scene} setShown={(n) => setScene({ ...scene, shown: n })} onClose={() => setScene(null)} onJoin={() => { setVisible(true); void startChat(scene.friend); }} busy={busy === "chat"} />}
      {chat && <ChatModal key={chat.id} childId={childId} initial={chat} onFinish={() => void finish()} busy={busy === "finish"} />}
      {done && <DoneModal done={done} onClose={() => setDone(null)} />}
    </main>
  );
}

function Pill({ children }: { children: React.ReactNode }) {
  return <p className="w-fit rounded-full bg-[#e6f6ee] px-3 py-1 text-xs font-bold tracking-wide text-[#0f6b45]">{children}</p>;
}

function SceneModal({ data, setShown, onClose, onJoin, busy }: { data: { scene: Scene; friend: StreetFriend; shown: number }; setShown: (n: number) => void; onClose: () => void; onJoin: () => void; busy: boolean }) {
  const { scene, friend, shown } = data;
  const end = shown >= scene.lines.length;
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [shown]);
  return (
    <div className="absolute inset-0 grid place-items-center bg-[#1e1a28]/70 p-4" role="dialog" aria-label="Listening in">
      <div className="flex max-h-full w-full max-w-lg flex-col gap-3 overflow-hidden rounded-3xl bg-card p-5 shadow-2xl">
        <div className="flex items-center justify-between gap-3">
          <div><p className="text-sm font-semibold tracking-widest text-muted uppercase">Listening in… you are invisible</p><h2 className="text-2xl font-semibold">{scene.title}</h2></div>
          <button onClick={onClose} className="rounded-lg px-3 py-1 text-muted underline">Leave</button>
        </div>
        <Pill>PRETEND FRIENDS · PLAYED BY AI</Pill>
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto py-1">
          {scene.lines.slice(0, shown).map((l, i) => (
            <div key={i} className={`flex items-start gap-2 ${l.who === "junior" ? "" : "flex-row-reverse"}`}>
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-paper text-2xl" title={l.name}>{l.emoji}</span>
              <p className={`rounded-2xl px-4 py-2 text-lg ${l.who === "junior" ? "bg-paper ring-1 ring-line" : "bg-[#e9efff]"}`}><span className="block text-xs font-bold text-muted">{l.name}</span>{l.text}</p>
            </div>
          ))}
          {end && scene.takeaway && <p className="rounded-2xl bg-good-bg px-4 py-3 text-good">💡 {scene.takeaway}</p>}
          <div ref={bottom} />
        </div>
        <div className="flex gap-2">
          {!end ? <button onClick={() => setShown(shown + 1)} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white">Keep listening</button>
            : <button onClick={onJoin} disabled={busy} className="h-14 flex-1 rounded-2xl bg-[#f6a21e] text-lg font-bold text-[#3a2412] disabled:opacity-50">{busy ? "…" : friend.can === "ask" ? `Join in: ask ${friend.name}` : `Join in: help ${friend.name}`}</button>}
          {!end && <button onClick={() => setShown(scene.lines.length)} className="h-14 rounded-2xl bg-paper px-4 font-semibold ring-1 ring-line">Skip to the end</button>}
        </div>
      </div>
    </div>
  );
}

function ChatModal({ childId, initial, onFinish, busy }: { childId: string; initial: FriendChatView; onFinish: () => void; busy: boolean }) {
  const [turns, setTurns] = useState(initial.turns);
  const [left, setLeft] = useState(initial.turns_left);
  const [text, setText] = useState("");
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState("");
  const [said, setSaid] = useState(initial.turns.filter((t) => t.role === "child").length);
  const { recording, micError, start, stop } = useRecorder();
  const end = useRef<HTMLDivElement>(null);
  const f = initial.friend;
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [turns, thinking]);

  async function send(input: { text?: string; audio?: Blob }) {
    if (thinking) return;
    setThinking(true); setError("");
    if (input.text) setTurns((t) => [...t, { role: "child", text: input.text! }]);
    try {
      const r = await sayToFriend(childId, initial.id, input);
      setTurns((t) => (input.audio ? [...t, { role: "child", text: r.heard ?? "…" }, { role: "friend", text: r.reply }] : [...t, { role: "friend", text: r.reply }]));
      setLeft(r.ended ? 0 : r.turns_left); setSaid((n) => n + 1); // a chat that drifted off topic ends: the friend has to go
    } catch (e) {
      if (input.text) setTurns((t) => t.slice(0, -1));
      setError(e instanceof ApiError ? e.message : "Can't reach the server. Try again.");
    } finally { setThinking(false); }
  }
  async function mic() {
    if (recording) { const a = await stop(); if (a) await send({ audio: a }); return; }
    await start();
  }
  return (
    <div className="absolute inset-0 grid place-items-center bg-[#1e1a28]/70 p-3" role="dialog" aria-label={`Chat with ${f.name}`}>
      <div className="flex h-full max-h-[40rem] w-full max-w-lg flex-col overflow-hidden rounded-3xl bg-card shadow-2xl">
        <div className="flex items-center gap-3 border-b border-line px-4 py-3">
          <span className="grid h-12 w-12 place-items-center rounded-full bg-paper text-3xl">{f.emoji}</span>
          <div className="min-w-0 flex-1"><p className="truncate text-xl font-semibold">{f.name}</p><Pill>PRETEND FRIEND · PLAYED BY AI</Pill></div>
          <button onClick={onFinish} disabled={busy || said < 1} className="rounded-xl bg-paper px-4 py-2 font-semibold ring-1 ring-line disabled:opacity-40">{busy ? "…" : "Finish"}</button>
        </div>
        <p className="bg-paper px-4 py-2 text-sm text-muted">
          {initial.mode === "help" ? `${f.name} is younger than you and asks the questions. Explain in your own words. If it isn't clear, you can ask what they mean.` : `Ask ${f.name} anything you're curious about. They can't do your homework, but they love helping you work things out.`}
        </p>
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4" aria-live="polite">
          {turns.map((t, i) => (
            <div key={i} className={`flex ${t.role === "child" ? "justify-end" : "justify-start"}`}>
              <p className={`max-w-[85%] rounded-2xl px-4 py-2 text-lg break-words ${t.role === "child" ? "bg-blue text-white" : "bg-paper ring-1 ring-line"}`}>{t.text}</p>
            </div>
          ))}
          {thinking && <p className="text-muted italic">{f.name} is thinking…</p>}
          <div ref={end} />
        </div>
        {(error || micError) && <p role="alert" className="px-4 pb-1 text-center text-wrong">{error || micError}</p>}
        {left > 0 ? (
          <form onSubmit={(e) => { e.preventDefault(); const v = text.trim(); if (v) { setText(""); void send({ text: v }); } }} className="flex items-center gap-2 border-t border-line p-3">
            <button type="button" onClick={() => void mic()} disabled={thinking} aria-pressed={recording}
              className={`h-14 shrink-0 rounded-2xl px-4 font-semibold disabled:opacity-40 ${recording ? "animate-pulse bg-wrong text-white" : "bg-paper ring-1 ring-line"}`}>{recording ? "Stop" : "Speak"}</button>
            <input value={text} onChange={(e) => setText(e.target.value)} disabled={thinking || recording} maxLength={600} placeholder={recording ? "Listening…" : "Type here"} aria-label="Your message"
              className="h-14 min-w-0 flex-1 rounded-2xl bg-paper px-4 text-lg ring-1 ring-line disabled:opacity-60" />
            <button disabled={thinking || !text.trim()} className="h-14 shrink-0 rounded-2xl bg-blue px-5 text-lg font-semibold text-white disabled:opacity-40">Send</button>
          </form>
        ) : <p className="border-t border-line p-4 text-center text-muted">{f.name} has to go now. Tap Finish.</p>}
        <p className="px-4 pb-2 text-center text-xs text-muted">{left} {left === 1 ? "message" : "messages"} left · don&apos;t share your name, address or phone</p>
      </div>
    </div>
  );
}

function DoneModal({ done, onClose }: { done: ChatFinish; onClose: () => void }) {
  return (
    <div className="absolute inset-0 grid place-items-center bg-[#1e1a28]/70 p-4" role="dialog" aria-label="All done">
      <div className="w-full max-w-md space-y-4 rounded-3xl bg-card p-6 text-center shadow-2xl">
        {done.stars > 0 && <p className="text-6xl" aria-hidden>{"⭐".repeat(done.stars)}</p>}
        <h2 className="text-3xl font-semibold">{done.mode === "help" ? (done.gets_it ? `${done.friend_name} gets it!` : "Nice try!") : "Good chat!"}</h2>
        <p className="text-xl">{done.praise}</p>
        {done.criteria.length > 0 && (
          <ul className="space-y-1.5 rounded-2xl bg-paper p-4 text-left text-base">
            {done.criteria.map((c) => <li key={c.text} className="flex gap-2"><span aria-hidden>{c.met ? "✅" : "⬜"}</span><span className={c.met ? "" : "text-muted"}>You {c.text}</span></li>)}
          </ul>
        )}
        {done.skill && <p className="text-lg text-muted">Working on <b>{done.skill.label.toLowerCase()}</b>: {done.skill.level}.</p>}
        <button onClick={onClose} className="h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white">Back to the street</button>
      </div>
    </div>
  );
}

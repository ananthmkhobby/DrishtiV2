"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ApiError, claimReward, deviceStatus, getToken, kidHomework, type Reward, linkTablet, listChildren, setStation, setToken, startHomework,
  setChildPin, unlockChild, wifiConnect, wifiNetworks, wifiStatus, type Child, type DeviceStatus, type KidHomework, type WifiNetwork,
} from "@/lib/api";
import { Avatar } from "@/components/Avatar";
import { Buddy } from "@/components/Buddy";
import { FirstRun, classicInput, ghostBtn, goldBtn } from "@/components/FirstRun";
import { BuddyRoom, newBuddySession, type BuddySession } from "@/components/BuddyRoom";
import { Screensaver } from "@/components/Screensaver";
import { Town } from "@/components/Town";
import { Books } from "@/components/Books";
import { History } from "@/components/History";
import { useSpeech } from "@/hooks/useVoice";

/**
 * The Drishti device, first run: Wi-Fi -> parent's code -> "send Hi on WhatsApp" -> the kid's side
 * (tap your name, tap a homework or a concept, start). Once linked and verified it opens straight to the kid's side.
 */
export default function Home() {
  const [step, setStep] = useState<"loading" | "wifi" | "code" | "whatsapp" | "kids">("loading");
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage is only readable after mount
    setStep(getToken("device") ? "whatsapp" : "wifi");
  }, []);
  const unlink = () => { setToken("device", null); setStep("wifi"); };
  if (step === "loading") return null;
  if (step === "wifi") return <WifiStep onDone={() => setStep("code")} />;
  if (step === "code") return <Link_ onDone={() => setStep("whatsapp")} />;
  if (step === "whatsapp") return <WhatsAppStep onDone={() => setStep("kids")} onLost={unlink} />;
  return <Kids onUnlink={unlink} onLocked={() => setStep("whatsapp")} />;
}

/** Step 1: get the device online. Lists networks where the device can join them itself (the Pi); otherwise just checks. */
function WifiStep({ onDone }: { onDone: () => void }) {
  const [state, setState] = useState<{ supported: boolean; online: boolean } | null>(null);
  const [nets, setNets] = useState<WifiNetwork[]>([]);
  const [pick, setPick] = useState<WifiNetwork | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const st = await wifiStatus();
      setState(st);
      if (st.supported) setNets((await wifiNetworks()).networks);
    } catch {
      setState({ supported: false, online: false });
    } finally {
      setBusy(false);
    }
  }, []);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount
  useEffect(() => { refresh(); }, [refresh]);

  async function join(e: React.FormEvent) {
    e.preventDefault();
    if (!pick) return;
    setBusy(true);
    setError("");
    try {
      await wifiConnect(pick.ssid, password);
      setPick(null);
      setPassword("");
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't connect. Try again.");
      setBusy(false);
    }
  }

  return (
    <FirstRun step={1} title="Welcome" sub="First, let's get online.">
      {state === null && <p className="serif text-center text-xl text-[#f6efdd]/60 italic">Checking…</p>}
      {state?.online && (
        <>
          <p className="classic-card serif rounded-2xl p-5 text-center text-xl text-[#e9d4a1]">✓ Connected to the internet</p>
          <button onClick={onDone} className={goldBtn}>Continue</button>
        </>
      )}
      {state && !state.online && pick && (
        <form onSubmit={join} className="space-y-4">
          <p className="serif text-center text-xl">Password for <b className="text-[#e9d4a1]">{pick.ssid}</b></p>
          <input type="password" autoFocus={true} value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Wi-Fi password" className={classicInput} />
          {error && <p role="alert" className="serif text-center text-[#ffb4a6] italic">{error}</p>}
          <button disabled={busy || (pick.secured && password.length < 8)} className={goldBtn}>{busy ? "Connecting…" : "Connect"}</button>
          <button type="button" onClick={() => { setPick(null); setError(""); }} className={ghostBtn}>Choose another network</button>
        </form>
      )}
      {state && !state.online && !pick && state.supported && (
        <>
          <ul className="max-h-80 space-y-2 overflow-y-auto">
            {nets.map((n) => (
              <li key={n.ssid}>
                <button onClick={() => setPick(n)} className="classic-card flex w-full items-center justify-between rounded-2xl px-5 py-4 text-left transition active:scale-[0.98] hover:border-[#d4af6a]">
                  <span className="serif text-xl text-[#f6efdd]">{n.ssid}</span>
                  <span className="text-xs tracking-wider text-[#e9d4a1]/70 uppercase">{n.secured ? "Secured" : "Open"} · {n.signal}%</span>
                </button>
              </li>
            ))}
            {nets.length === 0 && <li className="serif text-center text-lg text-[#f6efdd]/60 italic">No networks found yet.</li>}
          </ul>
          <button onClick={refresh} disabled={busy} className={ghostBtn}>{busy ? "Looking…" : "Look again"}</button>
        </>
      )}
      {state && !state.online && !state.supported && (
        <>
          <p className="serif text-center text-lg text-[#f6efdd]/75 italic">This device is not online. Connect it to Wi-Fi in its system settings, then check again.</p>
          <button onClick={refresh} disabled={busy} className={goldBtn}>{busy ? "Checking…" : "Check again"}</button>
        </>
      )}
    </FirstRun>
  );
}

/** Step 3: the parent's first WhatsApp message unlocks the device. Polls until the server has seen it. */
function WhatsAppStep({ onDone, onLost }: { onDone: () => void; onLost: () => void }) {
  const [st, setSt] = useState<DeviceStatus | null>(null);
  useEffect(() => {
    let live = true;
    const tick = () => deviceStatus().then((r) => {
      if (!live) return;
      if (r.verified) onDone(); else setSt(r);
    }).catch((e) => { if (live && e instanceof ApiError && e.status === 401) onLost(); });
    tick();
    const id = setInterval(tick, 3000);
    return () => { live = false; clearInterval(id); };
  }, [onDone, onLost]);
  if (!st) return null;
  return (
    <FirstRun step={3} title="Almost there" sub={<>A grown-up: send <b className="text-[#e9d4a1] not-italic">Hi</b> on WhatsApp to finish.</>}>
      {st.whatsapp_number && (
        <p className="classic-card serif rounded-2xl p-5 text-center text-3xl tracking-wide text-[#f6efdd]">+{st.whatsapp_number}</p>
      )}
      {st.whatsapp_link && <a href={st.whatsapp_link} className={`${goldBtn} grid place-items-center`}>Open WhatsApp</a>}
      <p className="serif text-center text-[#f6efdd]/60 italic">Use the phone number you registered with. This screen continues by itself.</p>
      <button onClick={onLost} className={ghostBtn}>Use a different code</button>
    </FirstRun>
  );
}

function Link_({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      setToken("device", (await linkTablet(code.trim())).access_token);
      onDone();
    } catch {
      setError("That code didn't work. Ask a grown-up for a new one.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <FirstRun step={2} title="Link this tablet" sub="A grown-up links it once. Type their code.">
      <form onSubmit={submit} className="space-y-4">
        <label htmlFor="code" className="sr-only">Link code</label>
        <input
          id="code" value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8))}
          autoCapitalize="characters" autoComplete="off" autoCorrect="off" spellCheck={false}
          placeholder="ABCD2345"
          className={`${classicInput} serif h-20 text-center text-4xl tracking-[0.3em]`}
        />
        {error && <p role="alert" className="serif text-center text-[#ffb4a6] italic">{error}</p>}
        <button disabled={busy || code.length < 8} className={goldBtn}>{busy ? "Linking…" : "Link this tablet"}</button>
      </form>
      <Link href="/guardian" className={`${ghostBtn} grid place-items-center`}>I&apos;m a parent or guardian</Link>
    </FirstRun>
  );
}

const IDLE_MS = 120_000; // nobody touched the device: back to the screensaver and the next child starts locked

/** After linking: screensaver -> who are you -> your PIN (or make one) -> the buddy's room -> homework when asked. */
function Kids({ onUnlink, onLocked }: { onUnlink: () => void; onLocked: () => void }) {
  const router = useRouter();
  const [children, setChildren] = useState<Child[] | null>(null);
  const [phase, setPhase] = useState<"saver" | "profiles" | "pin" | "room" | "homework" | "town">("saver");
  const [toTown, setToTown] = useState(false); // chose "Visit Namma Bengaluru" on the idle screen: after who-and-PIN, go there
  const [child, setChild] = useState<Child | null>(null);
  const [pin, setPin] = useState("");
  const [pinError, setPinError] = useState("");
  const voice = useSpeech();
  const [hwTab, setHwTab] = useState<"todo" | "history">("todo");
  const [session, setSession] = useState<BuddySession>(newBuddySession); // reset for every new sitting: the hello happens once

  // The buddy talks the child through each step, using its recorded voice (lib/voiceLines.ts).
  useEffect(() => {
    if (phase === "profiles") voice.speak("wake");
    else if (phase === "pin") voice.speak(pinError ? "pin_wrong" : child?.has_pin ? "pin_enter" : "pin_make");
    else if (phase === "saver") voice.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- say each line when the screen changes, not when sound is unmuted
  }, [phase, pinError]);

  const lost = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) onUnlink();
    if (e instanceof ApiError && e.code === "WHATSAPP_REQUIRED") onLocked();
  }, [onUnlink, onLocked]);

  useEffect(() => {
    listChildren().then(setChildren).catch((e) => { lost(e); setChildren([]); });
  }, [lost]);

  // Back to the screensaver after a quiet spell. Any touch, key or pointer move restarts the wait.
  useEffect(() => {
    if (phase === "saver") return;
    let t = setTimeout(sleep, IDLE_MS);
    function sleep() { setChild(null); setPin(""); setPhase("saver"); }
    const poke = () => { clearTimeout(t); t = setTimeout(sleep, IDLE_MS); };
    const evs = ["pointerdown", "pointermove", "keydown"] as const;
    evs.forEach((e) => window.addEventListener(e, poke));
    return () => { clearTimeout(t); evs.forEach((e) => window.removeEventListener(e, poke)); };
  }, [phase]);

  async function submitPin(entered: string) {
    if (!child) return;
    setPinError("");
    try {
      if (child.has_pin) await unlockChild(child.id, entered);
      else { await setChildPin(child.id, entered); setChild({ ...child, has_pin: true }); }
      setPin(entered);
      if (toTown) { setToTown(false); router.push(`/neighbourhood?child=${child.id}`); return; }
      setPhase("room");
    } catch (e) {
      lost(e);
      setPinError(e instanceof ApiError ? e.message : "Something went wrong. Try again.");
    }
  }

  if (phase === "saver") return <Screensaver onWake={() => { setToTown(false); setPhase("profiles"); }} onTown={() => { setToTown(true); setPhase("profiles"); }} />;
  if (phase === "town" && child) return <Town child={child} onLost={lost} onLeave={() => { setChild(null); setPin(""); setPhase("saver"); }} />;
  if (phase === "pin" && child) {
    return (
      <div className="kid-classic h-full">
        <PinPad dark name={child.name} error={pinError}
          title={child.has_pin ? `${child.name}, what's your secret code?` : `${child.name}, make a secret code`}
          hint={child.has_pin ? "" : "Pick 4 numbers you'll remember. Only you should know them."}
          onCancel={() => { setChild(null); setPinError(""); setPhase("profiles"); }} onSubmit={submitPin} />
      </div>
    );
  }
  if (phase === "room" && child) {
    return <BuddyRoom child={child} session={session} onHomework={(tab) => { setHwTab(tab ?? "todo"); setPhase("homework"); }} onLocked={onLocked}
      onExit={() => { setChild(null); setPin(""); setPhase("profiles"); }} />;
  }
  if (phase === "homework" && child) return <Homework child={child} pin={pin} initialTab={hwTab} onAsk={(material, message) => { session.seed("learn", material, message); setPhase("room"); }} onBack={() => setPhase("room")} onLost={lost} />;
  const hour = new Date().getHours();
  const hello = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  return (
    <main className="kid-classic flex h-full flex-col items-center justify-center gap-9 overflow-y-auto px-6 py-8">
      <div className="classic-rise flex flex-col items-center gap-4 text-center">
        <div className="w-28"><Buddy mood="excited" /></div>
        <p className="eyebrow">{hello}</p>
        <h1 className="serif text-5xl tracking-tight text-[#f6efdd] sm:text-6xl">Who&apos;s here?</h1>
        <div className="gold-rule w-40" />
      </div>
      {children === null && <p className="serif text-center text-xl text-[#f6efdd]/60 italic">One moment…</p>}
      {children?.length === 0 && <p className="serif max-w-sm text-center text-xl text-[#f6efdd]/70 italic">No children yet. A grown-up can add them on the guardian page.</p>}
      <ul className="flex flex-wrap justify-center gap-6">
        {children?.map((c, i) => (
          <li key={c.id} className="classic-rise" style={{ animationDelay: `${0.12 + i * 0.08}s` }}>
            <button onClick={() => { setChild(c); setSession(newBuddySession()); setPinError(""); setPhase("pin"); }}
              className="classic-card group flex w-44 flex-col items-center gap-4 rounded-[1.75rem] px-5 pt-6 pb-5 transition active:scale-95 hover:border-[#d4af6a]">
              <span className="rounded-full p-1.5 ring-1 ring-[#d4af6a]/70 transition group-hover:ring-2"><Avatar name={c.avatar} /></span>
              <span className="serif text-2xl tracking-wide text-[#f6efdd]">{c.name}</span>
            </button>
          </li>
        ))}
      </ul>
      <nav className="flex justify-center gap-7 text-sm tracking-[0.18em] text-[#e9d4a1]/70 uppercase">
        <button onClick={() => setPhase("saver")} className="uppercase transition hover:text-[#e9d4a1]">Sleep</button>
        <Link href="/guardian" className="uppercase transition hover:text-[#e9d4a1]">Guardian</Link>
        <button onClick={onUnlink} className="uppercase transition hover:text-[#e9d4a1]">Unlink</button>
      </nav>
    </main>
  );
}

function subjectIcon(subject: string | null, kind?: string): string {
  const s = (subject ?? "").toLowerCase();
  if (kind === "concept") return "💡";
  if (/math|arith|algebra|geometry/.test(s)) return "➗";
  if (/science|physics|chem|bio/.test(s)) return "🔬";
  if (/english|language|hindi|kannada|read/.test(s)) return "📖";
  if (/social|history|geo|civic/.test(s)) return "🗺️";
  return "📚";
}

function Homework({ child, pin, initialTab, onAsk, onBack, onLost }: { child: Child; pin: string; initialTab: "todo" | "history" | "books"; onAsk: (material: string, message: string) => void; onBack: () => void; onLost: (e: unknown) => void }) {
  const router = useRouter();
  const [items, setItems] = useState<KidHomework[] | null>(null);
  const [reward, setReward] = useState<Reward | null>(null);
  const [picked, setPicked] = useState<KidHomework | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"todo" | "history" | "books">(initialTab);
  const [stand, setStand] = useState(false); // a phone propped on a stand: front camera, voice and a screen that stays on
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the saved choice is only readable after mount
  useEffect(() => { setStand(localStorage.getItem("drishti.stand") === "1"); }, []);
  const chooseStand = (on: boolean) => { setStand(on); try { localStorage.setItem("drishti.stand", on ? "1" : "0"); } catch { /* storage disabled */ } };

  useEffect(() => {
    kidHomework(child.id).then((r) => { setItems(r.homework); setReward(r.reward); }).catch((e) => { onLost(e); setItems([]); });
  }, [child.id, onLost]);

  async function start(hw: KidHomework, pin?: string) {
    setError("");
    try {
      const r = await startHomework(child.id, hw.homework_id, pin);
      setStation(r.access_token, r.station_id);
      router.push(`/learn?child=${child.id}${stand ? "&stand=1" : ""}`);
    } catch (e) {
      onLost(e);
      setError(e instanceof ApiError ? e.message : "Something went wrong. Try again.");
    }
  }

  if (picked && child.has_pin) return <PinPad name={child.name} error={error} onCancel={() => { setPicked(null); setError(""); }} onSubmit={(pin) => start(picked, pin)} />;

  return (
    <main className="mx-auto flex h-full max-w-2xl flex-col gap-5 px-6 pt-[4.5rem] pb-8">
      {/* The header sits level with the round mute button, which owns the top-right corner. */}
      <div className="flex min-h-11 items-center gap-3 pr-14">
        <Avatar name={child.avatar} size="sm" />
        <h1 className="min-w-0 flex-1 truncate text-3xl font-semibold tracking-tight">Hi {child.name}!</h1>
        <button onClick={onBack} className="shrink-0 rounded-full bg-paper px-4 py-2 text-base font-semibold text-muted active:opacity-70">← Buddy</button>
      </div>
      <nav className="flex gap-1 rounded-full bg-paper p-1 shadow-inner" aria-label="Homework or history">
        {([["todo", "To do"], ["history", "📒 My work"], ["books", "📘 Books"]] as const).map(([id, label]) => (
          <button key={id} onClick={() => setTab(id)} aria-current={tab === id}
            className={`flex-1 rounded-full px-2 py-2.5 text-base font-semibold whitespace-nowrap transition sm:px-4 sm:text-lg ${tab === id ? "bg-card text-ink shadow-sm ring-1 ring-line" : "text-muted"}`}>{label}</button>
        ))}
      </nav>
      {tab === "history" && <History child={child} onLost={onLost} onAsk={onAsk} />}
      {tab === "books" && <Books child={child} onLost={onLost} />}
      {tab === "todo" && reward && <RewardBanner childId={child.id} reward={reward} />}
      {tab === "todo" && items?.length === 0 && (
        <div className="rounded-3xl bg-card p-8 text-center ring-1 ring-line">
          <p className="text-5xl" aria-hidden>🌟</p>
          <p className="mt-3 text-xl font-semibold">All clear!</p>
          <p className="mt-1 text-muted">Nothing to do right now. Enjoy your day, or take a walk down the street.</p>
        </div>
      )}
      {tab === "todo" && error && <p role="alert" className="text-wrong">{error}</p>}
      {tab === "todo" && (
        <button type="button" role="switch" aria-checked={stand} onClick={() => chooseStand(!stand)}
          className={`flex items-center gap-4 rounded-3xl p-4 text-left ring-1 transition active:opacity-80 ${stand ? "bg-blue/10 ring-blue/40" : "bg-paper ring-line"}`}>
          <span className="grid size-11 shrink-0 place-items-center rounded-2xl bg-card text-2xl shadow-sm" aria-hidden>📱</span>
          <span className="min-w-0 flex-1">
            <span className="block text-lg font-semibold">Phone on a stand</span>
            <span className="block text-sm text-muted">Front camera and voice. Say hint, check, next or repeat.</span>
          </span>
          <span className={`relative h-8 w-14 shrink-0 rounded-full transition ${stand ? "bg-blue" : "bg-line"}`} aria-hidden>
            <span className={`absolute top-1 size-6 rounded-full bg-white shadow transition-all ${stand ? "left-7" : "left-1"}`} />
          </span>
        </button>
      )}
      {tab === "todo" && <ul className="space-y-3 overflow-y-auto">
        {items?.map((h) => (
          <li key={h.homework_id}>
            <button
              onClick={() => (child.has_pin && !pin ? setPicked(h) : start(h, pin || undefined))}
              className="flex w-full items-center gap-4 rounded-3xl bg-card p-4 text-left shadow-sm ring-1 ring-line transition active:scale-[0.98] active:opacity-80"
            >
              <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-paper text-2xl" aria-hidden>{subjectIcon(h.subject, h.kind)}</span>
              <div className="min-w-0 flex-1">
                <p className="line-clamp-2 text-xl leading-snug font-semibold">{h.title}</p>
                <p className="truncate text-muted">
                  {h.kind === "concept" ? "Learn · " : ""}{h.subject}{h.total ? ` · ${h.total} question${h.total === 1 ? "" : "s"}` : ""}{h.due_on ? ` · due ${new Date(h.due_on + "T00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}` : ""}
                </p>
              </div>
              <span className={`rounded-full px-4 py-2 text-lg font-semibold ${h.status === "done" ? "bg-good-bg text-good" : "bg-paper text-blue"}`}>
                {h.status === "done" ? "Done ✓" : h.status === "new" ? (h.kind === "concept" ? "Learn" : "Start") : `${h.solved}/${h.total}`}
              </span>
            </button>
          </li>
        ))}
      </ul>}
    </main>
  );
}

// The claim lives on the server (once a day). This is still only a countdown on screen, not a device lock.
function RewardBanner({ childId, reward }: { childId: string; reward: Reward }) {
  const [endsAt, setEndsAt] = useState<number | null>(reward.ends_at ? Date.parse(reward.ends_at) : null);
  const [now, setNow] = useState(0);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the clock is only readable after mount
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  async function claim() {
    try {
      const r = await claimReward(childId);
      if (r.ends_at) setEndsAt(Date.parse(r.ends_at));
    } catch { /* not earned yet, or offline: the button stays */ }
    setNow(Date.now());
  }

  const base = "rounded-3xl p-5 text-xl font-semibold";
  if (endsAt !== null) {
    const secs = Math.max(0, Math.round((endsAt - now) / 1000));
    return secs > 0 ? (
      <p role="status" className={`${base} bg-good-bg text-center text-good`}>
        {reward.label}: <span className="font-mono text-3xl">{Math.floor(secs / 60)}:{String(secs % 60).padStart(2, "0")}</span> left
      </p>
    ) : (
      <p className={`${base} bg-paper text-center text-muted`}>{reward.label} time is over for today. Well done!</p>
    );
  }
  if (!reward.earned) {
    return (
      <p className={`${base} bg-paper text-muted`}>
        🔒 {reward.left > 0 ? `Finish ${reward.left} more homework to unlock` : "Finish your homework to unlock"} {reward.minutes} min of {reward.label}
      </p>
    );
  }
  return (
    <button onClick={claim} className={`${base} bg-good text-white active:opacity-80`}>
      🎉 All done! Unlock {reward.minutes} min of {reward.label}
    </button>
  );
}

function PinPad({ name, error, title, hint, dark, onCancel, onSubmit }: {
  name: string; error: string; title?: string; hint?: string; dark?: boolean; onCancel: () => void; onSubmit: (pin: string) => void;
}) {
  const [pin, setPin] = useState("");
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- clear the entry after a wrong PIN
    if (error) setPin("");
  }, [error]);
  const press = (d: string) => setPin((p) => (p.length < 6 ? p + d : p));
  if (dark) {
    return (
      <main className="classic-rise mx-auto flex h-full max-w-xs flex-col justify-center gap-6 px-6">
        <div className="space-y-3 text-center">
          <p className="eyebrow">{hint ? "A new secret code" : "Secret code"}</p>
          <h1 className="serif text-3xl leading-snug text-[#f6efdd]">{title ?? `${name}'s PIN`}</h1>
          {hint && <p className="serif text-[#f6efdd]/70 italic">{hint}</p>}
        </div>
        <div aria-live="polite" aria-label={`${pin.length} digits entered`} className="flex h-8 items-center justify-center gap-4">
          {Array.from({ length: Math.max(4, pin.length) }, (_, i) => (
            <span key={i} className={`size-3.5 rounded-full border transition ${i < pin.length ? "border-[#d4af6a] bg-[#d4af6a] shadow-[0_0_12px_rgba(212,175,106,0.7)]" : "border-[#d4af6a]/50"}`} />
          ))}
        </div>
        {error && <p role="alert" className="serif text-center text-[#ffb4a6] italic">{error}</p>}
        <div className="grid grid-cols-3 gap-y-4">
          {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
            <button key={d} onClick={() => press(d)} className="classic-key serif size-[4.5rem] justify-self-center rounded-full text-3xl">{d}</button>
          ))}
          <button onClick={onCancel} className="size-[4.5rem] justify-self-center rounded-full text-sm tracking-[0.18em] text-[#e9d4a1]/75 uppercase transition hover:text-[#e9d4a1]">Back</button>
          <button onClick={() => press("0")} className="classic-key serif size-[4.5rem] justify-self-center rounded-full text-3xl">0</button>
          <button onClick={() => pin.length >= 4 && onSubmit(pin)} disabled={pin.length < 4}
            className="size-[4.5rem] justify-self-center rounded-full bg-gradient-to-b from-[#e9d4a1] to-[#b8924a] text-sm font-semibold tracking-[0.18em] text-[#1a1405] uppercase shadow-[0_8px_20px_-8px_rgba(212,175,106,0.8)] transition active:scale-95 disabled:opacity-30">Enter</button>
        </div>
      </main>
    );
  }
  return (
    <main className="mx-auto flex h-full max-w-xs flex-col justify-center gap-6 px-6">
      <h1 className="text-center text-3xl font-semibold">{title ?? `${name}'s PIN`}</h1>
      {hint && <p className="-mt-3 text-center text-muted">{hint}</p>}
      <p aria-live="polite" className="h-10 text-center text-4xl tracking-[0.5em]">{"●".repeat(pin.length) || " "}</p>
      {error && <p role="alert" className="text-center text-wrong">{error}</p>}
      <div className="grid grid-cols-3 gap-3">
        {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
          <button key={d} onClick={() => press(d)} className="h-16 rounded-2xl bg-card text-2xl font-semibold text-ink ring-1 ring-line active:opacity-60">{d}</button>
        ))}
        <button onClick={onCancel} className="h-16 rounded-2xl text-muted">Back</button>
        <button onClick={() => press("0")} className="h-16 rounded-2xl bg-card text-2xl font-semibold text-ink ring-1 ring-line active:opacity-60">0</button>
        <button onClick={() => pin.length >= 4 && onSubmit(pin)} disabled={pin.length < 4} className="h-16 rounded-2xl bg-blue text-xl font-semibold text-white disabled:opacity-40">Go</button>
      </div>
    </main>
  );
}

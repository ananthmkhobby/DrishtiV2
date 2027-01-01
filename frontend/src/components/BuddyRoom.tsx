"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, buddyChat, buddyMaterial, type BuddyMode, type BuddyMsg, type Child, type ScanLine } from "@/lib/api";
import { shrinkImageFile } from "@/lib/notebook";
import { Buddy, type Mood } from "@/components/Buddy";
import { useListen, useSpeech } from "@/hooks/useVoice";
import { setMuted } from "@/lib/sound";
import { setMuteButtonHidden } from "./MuteButton";
import { parseCommand, type VoiceCommand } from "@/lib/voiceCommands";

const TABS: { id: BuddyMode | "homework"; label: string; icon: string }[] = [
  { id: "chat", label: "Chat", icon: "💬" },
  { id: "homework", label: "Homework", icon: "📚" },
  { id: "learn", label: "Learn", icon: "📖" },
  { id: "curiosity", label: "Curious", icon: "🔭" },
];

// What the buddy is told when the child shows a page, so it starts explaining. Never shown on screen.
const SHOWN = "(I just showed you a page from my book. Tell me in simple words what it is about, then ask what I want help with.)";

/** What the buddy remembers of one activity, so coming back to it (or back from homework) does not start over. */
interface ModeState { msgs: BuddyMsg[]; said: string; reply: string; mood: Mood; chips: string[]; material: string; read: ScanLine[] }

/**
 * One child's sitting with the buddy: from picking their profile until they say bye or the screen sleeps.
 * The hello happens once per sitting; every activity keeps its own conversation while the child moves around.
 */
export interface BuddySession {
  greeted(): boolean;
  setGreeted(): void;
  mode(): BuddyMode;
  load(m: BuddyMode): ModeState | undefined;
  save(m: BuddyMode, s: ModeState): void;
  /** Ask the room to open an activity on some text as soon as it is shown (for example "explain this homework question"). */
  seed(m: BuddyMode, material: string, message: string): void;
  hasSeed(): boolean;
  takeSeed(): { mode: BuddyMode; material: string; message: string } | undefined;
}
export function newBuddySession(): BuddySession {
  let greeted = false;
  let mode: BuddyMode = "chat";
  const modes: Partial<Record<BuddyMode, ModeState>> = {};
  let pending: { mode: BuddyMode; material: string; message: string } | undefined;
  return {
    greeted: () => greeted, setGreeted: () => { greeted = true; }, mode: () => mode,
    load: (m) => modes[m], save: (m, s) => { mode = m; modes[m] = s; },
    seed: (m, material, message) => { pending = { mode: m, material, message }; },
    hasSeed: () => !!pending,
    takeSeed: () => { const p = pending; pending = undefined; return p; },
  };
}

/** The kid's room: the buddy greets, chats, and helps in learn or curiosity mode. Homework hands over to the homework screen. */
export function BuddyRoom({ child, session, onHomework, onExit, onLocked }: {
  child: Child; session: BuddySession; onHomework: (tab?: "todo" | "history") => void; onExit: () => void; onLocked: () => void;
}) {
  // The room has its own sound button in the top bar, so the global one steps aside (see MuteButton).
  useEffect(() => { setMuteButtonHidden(true); return () => setMuteButtonHidden(false); }, []);
  const back = session.hasSeed() ? undefined : session.load(session.mode()); // coming back from homework: carry on where the child was
  const [mode, setMode] = useState<BuddyMode>(session.mode());
  const [msgs, setMsgs] = useState<BuddyMsg[]>(back?.msgs ?? []);
  const [said, setSaid] = useState(back?.said ?? "");        // the child's latest line, shown above the bubble
  const [reply, setReply] = useState(back?.reply ?? "");
  const [mood, setMood] = useState<Mood>(back?.mood ?? "happy");
  const [chips, setChips] = useState<string[]>(back?.chips ?? []);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");
  const [material, setMaterial] = useState(back?.material ?? "");
  const [read, setRead] = useState<ScanLine[]>(back?.read ?? []);   // what the page scan saw, line by line (hidden unless asked for)
  const [showRead, setShowRead] = useState(false);
  const [handsFree, setHandsFree] = useState(false); // after each reply, start listening by itself
  const booted = useRef(false);
  const armed = useRef(false);                        // a reply has just arrived and the child has not had their turn yet
  const voice = useSpeech({ childId: child.id });
  const fileRef = useRef<HTMLInputElement>(null);
  const live = useRef(0); // ignores an answer that arrives after the child switched mode

  const ask = useCallback(async (m: BuddyMode, history: BuddyMsg[], mat: string) => {
    const ticket = ++live.current;
    setBusy(true);
    setMood("thinking");
    try {
      const r = await buddyChat(child.id, m, history, mat, session.greeted());
      if (ticket !== live.current) return;
      setReply(r.reply);
      setMood(r.mood);
      setChips(r.suggestions);
      setMsgs([...history, { role: "assistant", content: r.reply }]);
      session.setGreeted();
      armed.current = true;
      voice.speak(r.reply, r.mood);
    } catch (e) {
      if (ticket !== live.current) return;
      if (e instanceof ApiError && e.code === "WHATSAPP_REQUIRED") onLocked();
      const msg = e instanceof ApiError ? e.message : "I can't reach the internet right now. Let's try again in a moment!";
      setReply(msg);
      setMood("gentle");
      voice.speak(msg);
    } finally {
      if (ticket === live.current) setBusy(false);
    }
  }, [child.id, onLocked, voice, session]);

  const snapshot = useCallback(() => session.save(mode, { msgs, said, reply, mood, chips, material, read }),
    [session, mode, msgs, said, reply, mood, chips, material, read]);

  // Starting an activity: the buddy speaks first, but only the very first time (the hello); after that it just
  // picks up where the child left off in that activity, or opens a new one without saying hello again.
  const enter = useCallback((m: BuddyMode) => {
    voice.stop();
    live.current++; // drop an answer still on its way for the activity being left
    setBusy(false);
    setMode(m);
    const kept = session.load(m);
    if (kept?.reply) {
      setMsgs(kept.msgs); setSaid(kept.said); setReply(kept.reply); setMood(kept.mood); setChips(kept.chips); setMaterial(kept.material); setRead(kept.read); setShowRead(false);
      return;
    }
    setMsgs([]); setSaid(""); setReply(""); setChips([]); setMaterial(""); setRead([]); setShowRead(false);
    ask(m, [], "");
  }, [ask, voice, session]);
  /* eslint-disable react-hooks/set-state-in-effect, react-hooks/exhaustive-deps -- open the activity once on arrival */
  useEffect(() => {
    if (booted.current) return; // React runs effects twice in development: open the activity only once
    booted.current = true;
    const seed = session.takeSeed();
    if (seed) {
      const history: BuddyMsg[] = [{ role: "user", content: seed.message }];
      setMode(seed.mode); setMaterial(seed.material); setMsgs(history); setSaid(""); setReply(""); setChips([]); setRead([]);
      ask(seed.mode, history, seed.material);
    } else if (!back?.reply) enter(session.mode());
  }, []);
  /* eslint-enable react-hooks/set-state-in-effect, react-hooks/exhaustive-deps */

  function send(t: string) {
    const line = t.trim();
    if (!line || busy) return;
    const cmd = parseCommand(line);
    if (cmd) { runCommand(cmd); return; }
    const history: BuddyMsg[] = [...msgs, { role: "user", content: line }];
    setSaid(line); setText(""); setChips([]);
    setMsgs(history);
    ask(mode, history, material);
  }
  // Short commands ("homework", "let's learn", "mute", "bye") do what they say instead of being answered.
  function runCommand(cmd: VoiceCommand) {
    setText("");
    if (cmd.kind === "mode") {
      if (cmd.mode === "history") { snapshot(); onHomework("history"); }
      else tab(cmd.mode);
    }
    else if (cmd.kind === "mute") { voice.stop(); setMuted(true); setSaid(""); setReply("Okay, I'll be quiet. Say \"unmute\" or tap 🔇 when you want me to talk again."); }
    else if (cmd.kind === "unmute") { setMuted(false); setSaid(""); setReply("Yay, I can talk again! 😊"); }
    else { voice.stop(); onExit(); }
  }
  const listen = useListen(send, { childId: child.id });

  // Hands-free: once the buddy has finished answering, it is the child's turn, so open the microphone.
  // One turn per reply: silence from the child ends it, and nothing reopens until the buddy speaks again.
  const { listening, transcribing, start: startListening } = listen;
  useEffect(() => {
    if (handsFree && armed.current && !busy && !voice.speaking && !voice.pending && !listening && !transcribing && !showRead) {
      armed.current = false;
      startListening();
    }
  }, [handsFree, busy, voice.speaking, voice.pending, listening, transcribing, showRead, startListening]);

  async function pickFile(f: File | undefined) {
    if (!f) return;
    voice.stop();
    setBusy(true); setMood("thinking"); setReply("Let me take a look…"); setChips([]);
    try {
      const compact = await shrinkImageFile(f);
      const { text: t, scan } = await buddyMaterial(child.id, compact);
      setMaterial(t);
      setRead(scan?.lines ?? []);
      setSaid("");
      const history: BuddyMsg[] = [{ role: "user", content: SHOWN }];
      setMsgs(history);
      ask("learn", history, t);
    } catch (e) {
      setReply(e instanceof ApiError ? e.message : "I couldn't read that. Try again!");
      setMood("gentle");
      setBusy(false);
    }
  }

  const tab = (id: BuddyMode | "homework") => {
    snapshot();
    if (id === "homework") onHomework("todo");
    else if (id !== mode) enter(id);
  };
  const talking = voice.speaking && !busy;

  return (
    <main className="kid-sky relative flex h-full flex-col overflow-hidden">
      <header className="flex flex-wrap items-center gap-2 px-3 py-3 sm:flex-nowrap sm:gap-3 sm:px-4">
        <nav className="kid-glass order-2 flex min-w-0 basis-full gap-1 sm:order-none sm:basis-0 sm:flex-1 overflow-x-auto rounded-full p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" aria-label="What shall we do?">
          {TABS.map((t) => (
            <button key={t.id} onClick={() => tab(t.id)} aria-current={t.id === mode}
              className={`flex-1 shrink-0 whitespace-nowrap rounded-full px-3 py-2 text-base font-semibold transition active:scale-95 sm:text-lg ${t.id === mode ? "bg-white text-[#1d1f4e]" : "text-white/80"}`}>
              <span aria-hidden>{t.icon}</span> {t.label}
            </button>
          ))}
        </nav>
        <div className="order-1 ml-auto flex items-center gap-2 sm:order-none sm:ml-0 sm:gap-3">
        {listen.supported && (
          <button onClick={() => { armed.current = !handsFree; setHandsFree(!handsFree); if (handsFree) listen.stop(); }} aria-pressed={handsFree}
            aria-label="Hands-free talking" title="Hands-free: I listen after every answer"
            className={`grid h-11 place-items-center rounded-full px-3 text-lg ${handsFree ? "bg-[#ffd34d] text-[#3a2600]" : "kid-glass"}`}>
            🎙 <span className="ml-1 hidden text-base font-semibold sm:inline">{handsFree ? "Hands-free on" : "Hands-free"}</span>
          </button>
        )}
        {(
          <button onClick={voice.toggle} aria-label={voice.enabled ? "Mute buddy" : "Unmute buddy"} className="kid-glass grid size-11 place-items-center rounded-full text-xl">
            {voice.enabled ? "🔊" : "🔇"}
          </button>
        )}
        <button onClick={() => { voice.stop(); onExit(); }} className="kid-glass shrink-0 rounded-full px-4 py-2 text-base">Bye<span className="hidden sm:inline"> {child.name.split(" ")[0]}</span></button>
        </div>
      </header>

      <section className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-4 sm:gap-4 sm:px-6">
        <div className="w-[min(52vw,28vh)] min-w-28"><Buddy mood={mood} talking={talking} /></div>
        {said && <p className="buddy-pop max-w-xl rounded-2xl bg-white/15 px-4 py-2 text-lg text-white/80">{said}</p>}
        <div key={reply} className="buddy-pop kid-glass kid-scroll max-h-[34vh] w-full max-w-2xl overflow-y-auto rounded-3xl px-4 py-3 text-center text-xl leading-snug sm:px-6 sm:py-4 sm:text-2xl" aria-live="polite">
          {busy && !reply ? <span className="text-white/60">…</span> : reply}
        </div>
        {mode === "learn" && !material && (
          <div className="flex gap-3">
            <button onClick={() => { fileRef.current?.setAttribute("capture", "environment"); fileRef.current?.setAttribute("accept", "image/*"); fileRef.current?.click(); }}
              className="rounded-2xl bg-white px-6 py-4 text-xl font-semibold text-[#1d1f4e] active:scale-95">📷 Show a page</button>
            <button onClick={() => { fileRef.current?.removeAttribute("capture"); fileRef.current?.setAttribute("accept", "application/pdf,image/*"); fileRef.current?.click(); }}
              className="kid-glass rounded-2xl px-6 py-4 text-xl font-semibold active:scale-95">📄 Choose a PDF</button>
          </div>
        )}
        {mode === "learn" && material && (
          <div className="flex gap-5 text-white/70">
            <button onClick={() => { setMaterial(""); setRead([]); setMsgs([]); setReply("Show me another page!"); setChips([]); }} className="underline">Show a different page</button>
            {read.length > 0 && <button onClick={() => setShowRead(true)} className="underline">🔍 What I read</button>}
          </div>
        )}
        <input ref={fileRef} type="file" hidden onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
      </section>

      <footer className="space-y-3 px-4 pb-5">
        {chips.length > 0 && !(mode === "learn" && !material) && (
          <ul className="flex flex-wrap justify-center gap-2">
            {chips.map((c) => (
              <li key={c}><button onClick={() => send(c)} className="kid-glass rounded-full px-4 py-2 text-lg active:scale-95">{c}</button></li>
            ))}
          </ul>
        )}
        {listen.error && <p role="alert" className="text-center text-base text-[#ffd34d]">{listen.error}</p>}
        <form onSubmit={(e) => { e.preventDefault(); send(text); }} className="kid-glass mx-auto flex max-w-2xl items-center gap-2 rounded-full p-2">
          {listen.supported && (
            <button type="button" onClick={() => { voice.stop(); (listen.listening ? listen.stop : listen.start)(); }} disabled={listen.transcribing}
              aria-label={listen.listening ? "Done talking" : "Talk to buddy"}
              className={`grid size-12 shrink-0 place-items-center rounded-full text-2xl ${listen.listening ? "animate-pulse bg-[#ff5d73]" : "bg-white/15"} disabled:opacity-60`}>
              {listen.transcribing ? "⏳" : "🎤"}
            </button>
          )}
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={300} placeholder={listen.listening ? "I'm listening…" : listen.transcribing ? "Got it…" : "Ask me…"}
            className="h-12 min-w-0 flex-1 bg-transparent px-3 text-xl text-white placeholder:text-white/50 focus:outline-none" />
          <button disabled={busy || !text.trim()} className="h-12 shrink-0 rounded-full bg-[#ffd34d] px-5 text-lg font-bold text-[#3a2600] disabled:opacity-40">Send</button>
        </form>
      </footer>
      {showRead && (
        <ReadBack lines={read} onClose={() => setShowRead(false)}
          onUse={(lines) => { setRead(lines); setMaterial(lines.map((l) => l.text).join("\n")); setShowRead(false); }} />
      )}
    </main>
  );
}

const WHY: Record<string, string> = {
  low_confidence: "faint", handwriting: "handwriting", notation: "numbers or symbols", tiny: "very short",
};

/** For a grown-up to check what the page scan understood, and fix a line. Not shown to the child unless opened. */
function ReadBack({ lines, onClose, onUse }: { lines: ScanLine[]; onClose: () => void; onUse: (l: ScanLine[]) => void }) {
  const [draft, setDraft] = useState(lines);
  const changed = draft.some((l, i) => l.text !== lines[i].text);
  return (
    <div role="dialog" aria-label="What I read from the page" className="absolute inset-0 z-20 flex flex-col bg-[#14163a]/95 p-4 text-white backdrop-blur">
      <div className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col gap-3">
        <h2 className="text-2xl font-semibold">What I read</h2>
        <p className="text-sm text-white/60">Check the words below. If a line is wrong, fix it, then tap Use these.</p>
        <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto">
          {draft.map((l, i) => (
            <li key={i} className="kid-glass rounded-2xl p-3">
              <input value={l.text} aria-label={`Line ${i + 1}`} onChange={(e) => setDraft(draft.map((d, j) => (j === i ? { ...d, text: e.target.value } : d)))}
                className="w-full bg-transparent text-lg focus:outline-none" />
              <p className="mt-1 flex flex-wrap gap-2 text-xs text-white/60">
                <span>{l.source === "ai" ? "read by AI" : "read on this device"}</span>
                <span>{Math.round(l.conf * 100)}% sure</span>
                {l.unclear && <span className="text-[#ffd34d]">hard to make out</span>}
                {l.reasons.map((r) => <span key={r}>checked: {WHY[r] ?? r}</span>)}
                {l.offline_text && <span>device first saw “{l.offline_text}”</span>}
              </p>
            </li>
          ))}
        </ul>
        <div className="flex justify-end gap-3">
          <button onClick={onClose} className="kid-glass rounded-full px-6 py-3 text-lg">Close</button>
          <button onClick={() => onUse(draft)} disabled={!changed} className="rounded-full bg-[#ffd34d] px-6 py-3 text-lg font-bold text-[#3a2600] disabled:opacity-40">Use these</button>
        </div>
      </div>
    </div>
  );
}

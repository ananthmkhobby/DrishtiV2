"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getStationId, getToken, revealAnswer, explainAnswer, setStation } from "@/lib/api";
import { useCamera } from "@/hooks/useCamera";
import { useLiveCoach } from "@/hooks/useLiveCoach";
import { Prompter } from "@/components/Prompter";
import type { StepView } from "@/lib/coach";
import { useSpeech } from "@/hooks/useVoice";
import { useWakeLock } from "@/hooks/useWakeLock";
import { useCommandListener } from "@/hooks/useCommandListener";
import { StandBar, StandSetup } from "@/components/StandControls";
import { speakable } from "@/lib/speakable";
import type { StandCommand } from "@/lib/standCommands";

export default function LearnPage() {
  const router = useRouter();
  const [stationId, setStationId] = useState<string | null>(null);
  const [stand, setStand] = useState(false);
  const [childId, setChildId] = useState<string | null>(null);

  useEffect(() => {
    const token = getToken("station");
    const id = getStationId();
    if (!token || !id) router.replace("/");
    else {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage and the address are only readable after mount
      setStationId(id);
      const q = new URLSearchParams(window.location.search);
      setStand(q.get("stand") === "1");
      setChildId(q.get("child"));
    }
  }, [router]);

  if (!stationId) return null;
  return <Learn stationId={stationId} stand={stand} childId={childId} onExit={() => { setStation(null, null); router.replace("/"); }} />;
}

/** `stand`: a phone propped up with the front camera on the student and the desk: the phone talks, listens for short commands, and keeps the screen on. */
function Learn({ stationId, stand, childId, onExit }: { stationId: string; stand: boolean; childId: string | null; onExit: () => void }) {
  const { videoRef, state, retry, startSample } = useCamera(stand ? "user" : "environment");
  const [started, setStarted] = useState(!stand); // a stand starts after the student presses Start (sound and mic need a tap first)
  const [paused, setPaused] = useState(false);
  // A concept opens on its lesson (until the first question is solved); null = not known yet. No looking while it's open.
  const [lessonOpen, setLessonOpen] = useState<boolean | null>(null);
  const voice = useSpeech({ childId: childId ?? undefined });
  const [shown, setShown] = useState<{ answer: string; steps: string[] } | null>(null);
  const [explaining, setExplaining] = useState(false);
  const { coach, looking, note, reading, frameUrl, progress, error, authLost, askHint, askHelp, checkNow, goNext } = useLiveCoach(stationId, videoRef, state === "ready" && lessonOpen === false && started, { stand, hold: voice.speaking || voice.pending || explaining || !!shown });
  const wake = useWakeLock(stand && started);
  const lastSpoken = useRef("");
  const say = useCallback((text: string) => { lastSpoken.current = text; voice.speak(speakable(text), "teacher"); }, [voice]);
  const questionLine = progress?.question_text ? `Question ${Math.max(progress.position, 1)} of ${progress.total}. ${progress.question_text}` : "";

  // The phone reads each new question aloud, then what the coach finds in the student's work.
  const spokenQ = useRef<string | null>(null);
  useEffect(() => {
    if (!stand || !started || lessonOpen !== false || !progress?.question_id || spokenQ.current === progress.question_id) return;
    spokenQ.current = progress.question_id;
    say(questionLine);
  }, [stand, started, lessonOpen, progress?.question_id, questionLine, say]);
  const spokenCoach = useRef("");
  useEffect(() => {
    if (!stand || !started || !["good", "check", "done", "help", "retake"].includes(coach.tone)) return;
    const line = [coach.headline, coach.detail, coach.question && `Think about this. ${coach.question}`, coach.hint && `Here is a hint. ${coach.hint}`].filter(Boolean).join(" ");
    if (line === spokenCoach.current) return;
    spokenCoach.current = line;
    voice.speak(speakable(line), "teacher");
  }, [stand, started, coach, voice]);

  const [revealError, setRevealError] = useState("");
  // Each time the child says "I don't understand", the AI explains again in simpler words. Kept per question; the server gets the earlier ones.
  const [explained, setExplained] = useState<string[]>([]);
  const reveal = async () => {
    setRevealError("");
    try { setShown(await revealAnswer(stationId)); setExplained([]); } catch (e) { setRevealError(e instanceof Error ? e.message : "Couldn't show it."); }
  };
  const explainSimpler = useCallback(async () => {
    if (explaining) return;
    setExplaining(true);
    try {
      const r = await explainAnswer(stationId, explained);
      setExplained((e) => [...e, r.text]);
      say(r.text);
    } catch (e) { say(e instanceof Error ? e.message : "I couldn't explain it just now."); }
    finally { setExplaining(false); }
  }, [stationId, explained, explaining, say]);
  const next = () => { setShown(null); setExplained([]); void goNext(); };
  // After the guided rounds the answer is shown automatically (and the question is marked for the parent to revise).
  const handedOver = useRef<string | null>(null);
  useEffect(() => {
    if (!coach.handOver || shown || !progress?.question_id || handedOver.current === progress.question_id) return;
    handedOver.current = progress.question_id;
    void reveal();
  }, [coach.handOver, shown, progress?.question_id]); // eslint-disable-line react-hooks/exhaustive-deps

  const onCommand = useCallback((c: StandCommand) => {
    if (c === "hint") { if (coach.canAskHint) void askHint(); else void askHelp(); }
    else if (c === "check") { checkNow(); voice.speak("Okay, looking."); }
    else if (c === "next") { void goNext(); }
    else if (c === "repeat") { say(questionLine || lastSpoken.current); }
    else if (c === "simpler") { if (shown) void explainSimpler(); else voice.speak("Ask for the answer first, then I can explain it."); }
    else if (c === "stop") { voice.stop(); onExit(); }
  }, [coach.canAskHint, askHint, askHelp, checkNow, goNext, say, questionLine, onExit, voice, shown, explainSimpler]);
  // While Drishti is guiding (it has just asked a question), what the child says aloud is their answer, not a command.
  const onSpeech = useCallback((text: string) => { if (coach.tone === "check" && coach.hint && !shown) void askHelp(text); }, [coach.tone, coach.hint, shown, askHelp]);
  const listener = useCommandListener(stand && started && lessonOpen === false, paused, onCommand, voice.speaking || voice.pending, onSpeech);
  const lesson = progress?.kind === "concept" ? progress.lesson : null;

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the first progress decides where a concept opens
    if (progress && lessonOpen === null) setLessonOpen(!!lesson && progress.solved === 0);
  }, [progress, lesson, lessonOpen]);

  useEffect(() => {
    if (authLost) onExit();
  }, [authLost, onExit]);

  const [showRead, setShowRead] = useState(false);
  if (progress?.done && !shown) return <AllDone title={progress.homework_title} total={progress.total} onExit={onExit} />;

  const last = !!progress && progress.solved >= progress.total - 1;
  return (
    <main className={`flex h-full flex-col gap-4 p-4 ${stand ? "overflow-y-auto" : "landscape:flex-row"}`}>
      {lesson && lessonOpen && <Lesson title={progress?.homework_title ?? null} text={lesson} onReady={() => setLessonOpen(false)} onExit={onExit} />}
      <div className={`flex flex-col gap-3 ${stand ? "shrink-0" : "min-h-0 flex-[3]"}`}>
        <div className="rounded-3xl bg-card p-5 ring-1 ring-line">
          <div className="flex items-center justify-between text-sm font-semibold tracking-wide text-muted uppercase">
            <span className="truncate">{progress?.homework_title ?? "Homework"}</span>
            {progress && progress.total > 0 && <span className="shrink-0 pl-3">Question {Math.max(progress.position, 1)} of {progress.total}</span>}
          </div>
          {progress && progress.total > 0 && (
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-paper" aria-hidden>
              <div className="h-full rounded-full bg-good transition-all" style={{ width: `${(progress.solved / progress.total) * 100}%` }} />
            </div>
          )}
          <p className={`mt-3 leading-snug font-semibold ${stand ? "text-3xl" : "text-2xl"}`}>{progress?.question_text ?? "Getting your question…"}</p>
        </div>
        <div className={`relative overflow-hidden rounded-3xl bg-ink ${stand ? "aspect-[4/3] w-full shrink-0" : "min-h-0 flex-1"}`}>
          <video ref={videoRef} playsInline muted className={`h-full w-full ${stand ? "object-cover" : "object-contain"}`} />
          {looking && <span className="absolute top-3 left-3 flex items-center gap-2 rounded-full bg-ink/70 px-3 py-1 text-sm text-white"><span className="h-2 w-2 animate-pulse rounded-full bg-white" aria-hidden />Reading…</span>}
          {frameUrl && (
            // eslint-disable-next-line @next/next/no-img-element -- a local blob of the frame just sent
            <img src={frameUrl} alt="The picture I last looked at" className="absolute top-3 right-3 h-20 rounded-lg border-2 border-white/80 object-cover shadow" />
          )}
          {reading.length > 0 && (
            <button onClick={() => setShowRead(true)} className="absolute bottom-3 left-3 rounded-full bg-ink/75 px-4 py-2 text-sm font-semibold text-white backdrop-blur active:opacity-80">🔍 What I read</button>
          )}
          {state !== "ready" && <CameraProblem state={state} onRetry={retry} onSample={startSample} />}
        </div>
        {stand && started && (
          <StandBar listening={listener.listening} heard={listener.heard} micError={listener.error} paused={paused} onPause={() => setPaused((p) => !p)} onCommand={onCommand} />
        )}
      </div>

      {showRead && <ReadPanel steps={reading} frameUrl={frameUrl} looking={looking} onClose={() => setShowRead(false)} />}
      <div className={`flex flex-col gap-3 ${stand ? "min-h-[45vh] shrink-0" : "min-h-0 flex-[2]"}`}>
        {stand && !started ? (
          <StandSetup onStart={() => { setStarted(true); voice.speak("Ready. I will read the first question."); }} onExit={onExit}
            health={{ camera: state === "ready", mic: !listener.supported ? "unsupported" : listener.error === "denied" ? "denied" : "ok", wake: wake.supported ? (wake.active ? "on" : "off") : "unsupported" }} />
        ) : shown ? (
          <AnswerCard shown={shown} onNext={next} last={last} explained={explained} explaining={explaining} onExplain={() => void explainSimpler()} />
        ) : (
          <Prompter coach={coach} looking={looking} note={note} onHint={askHint} onCheck={checkNow} onNext={goNext} lastQuestion={last} />
        )}
        {progress?.can_reveal && !shown && (
          <button onClick={reveal} className="self-center rounded-xl px-4 py-2 text-muted underline">Show me the answer</button>
        )}
        {lesson && <button onClick={() => setLessonOpen(true)} className="self-center text-muted underline">Read the lesson again</button>}
        {revealError && <p role="status" className="px-2 text-center text-muted">{revealError}</p>}
        {error && <p role="status" className="px-2 text-center text-muted">{error}</p>}
        <button onClick={onExit} className="self-center text-sm text-muted underline">Stop for now</button>
      </div>
    </main>
  );
}

const MARK: Record<string, { label: string; cls: string }> = {
  ok: { label: "looks right so far", cls: "bg-good-bg text-good" },
  wrong: { label: "look at this one again", cls: "bg-check-bg text-check" },
  pending: { label: "comes after the step to check", cls: "bg-paper text-muted" },
};

/** Hidden until asked for: the words the reader took from the notebook, so a child or grown-up can see if it read them right. */
function ReadPanel({ steps, frameUrl, looking, onClose }: { steps: StepView[]; frameUrl: string | null; looking: boolean; onClose: () => void }) {
  return (
    <div role="dialog" aria-modal="true" aria-label="What I read from your notebook" className="fixed inset-0 z-30 flex items-end justify-center bg-ink/60 p-3 backdrop-blur-sm sm:items-center" onClick={onClose}>
      <section onClick={(e) => e.stopPropagation()} className="flex max-h-[88%] w-full max-w-2xl flex-col gap-4 overflow-hidden rounded-3xl bg-card p-5 shadow-2xl ring-1 ring-line">
        <header className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-2xl font-semibold">What I read</h2>
            <p className="text-sm text-muted">{looking ? "Looking again…" : "This is what I made out from your notebook. If it is wrong, write a little bigger and show me again."}</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="grid size-10 shrink-0 place-items-center rounded-full bg-paper text-xl">✕</button>
        </header>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto sm:flex-row">
          {frameUrl && (
            // eslint-disable-next-line @next/next/no-img-element -- a local blob of the frame just sent
            <img src={frameUrl} alt="The picture I last looked at" className="h-40 w-full shrink-0 rounded-2xl object-cover ring-1 ring-line sm:h-auto sm:w-44" />
          )}
          <ol className="min-w-0 flex-1 space-y-2">
            {steps.map((r, i) => {
              const m = MARK[r.mark] ?? MARK.ok;
              return (
                <li key={i} className="rounded-2xl bg-paper p-3">
                  <p className="font-mono text-lg break-words">{r.text}</p>
                  <p className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
                    <span className={`rounded-full px-2 py-0.5 font-semibold ${m.cls}`}>{m.label}</span>
                    {r.conf !== undefined && <span className={r.conf < 0.6 ? "font-semibold text-check" : "text-muted"}>{Math.round(r.conf * 100)}% sure{r.conf < 0.6 ? " · hard to read" : ""}</span>}
                  </p>
                </li>
              );
            })}
          </ol>
        </div>
      </section>
    </div>
  );
}

function AnswerCard({ shown, onNext, last, explained, explaining, onExplain }: { shown: { answer: string; steps: string[] }; onNext: () => void; last: boolean; explained: string[]; explaining: boolean; onExplain: () => void }) {
  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-3xl bg-card ring-1 ring-line">
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-5">
        <p className="text-sm font-semibold tracking-wide text-muted uppercase">Here is how it works</p>
        {shown.steps.length > 0 && (
          <ol className="list-decimal space-y-2 pl-6 text-lg">
            {shown.steps.map((s, i) => <li key={i}>{s}</li>)}
          </ol>
        )}
        <p className="rounded-2xl bg-good-bg p-4 text-xl text-good"><span className="font-semibold">Answer:</span> {shown.answer}</p>
        {explained.map((t, i) => (
          <p key={i} className="rounded-2xl bg-[#eceafd] p-4 text-lg"><span className="font-semibold">{i === 0 ? "In other words:" : "Even simpler:"}</span> {t}</p>
        ))}
        {explained.length < 4 ? (
          <button onClick={onExplain} disabled={explaining} className="h-14 rounded-2xl bg-card text-lg font-semibold text-blue ring-1 ring-blue disabled:opacity-60 active:opacity-80">
            {explaining ? "Thinking…" : explained.length ? "Still not clear? Explain it simpler" : "I don't understand. Explain it simply"}
          </button>
        ) : <p className="text-muted">Still tricky? That&apos;s okay. Ask your parent or teacher to sit with you on this one.</p>}
        <p className="text-muted">This one is done. Try the next one on your own first. You can do it.</p>
      </div>
      <div className="border-t border-line p-4">
        <button onClick={onNext} className="h-16 w-full rounded-2xl bg-blue text-xl font-semibold text-white active:opacity-80">
          {last ? "Finish" : "Next question"}
        </button>
      </div>
    </section>
  );
}

function Lesson({ title, text, onReady, onExit }: { title: string | null; text: string; onReady: () => void; onExit: () => void }) {
  return (
    <div role="dialog" aria-modal="true" aria-labelledby="lesson-title" className="fixed inset-0 z-20 overflow-y-auto bg-paper">
    <div className="mx-auto flex h-full max-w-2xl flex-col gap-4 p-6">
      <p className="text-sm font-semibold tracking-wide text-muted uppercase">Let&apos;s learn</p>
      <h1 id="lesson-title" className="text-4xl font-semibold">{title ?? "Today’s idea"}</h1>
      <article className="min-h-0 flex-1 space-y-4 overflow-y-auto rounded-3xl bg-card p-6 text-xl leading-relaxed ring-1 ring-line">
        {text.split(/\n\s*\n/).map((para, i) => <p key={i}>{para}</p>)}
      </article>
      <button onClick={onReady} className="h-16 rounded-2xl bg-blue text-xl font-semibold text-white active:opacity-80">I&apos;m ready to practise</button>
      <button onClick={onExit} className="self-center text-sm text-muted underline">Stop for now</button>
    </div>
    </div>
  );
}

function AllDone({ title, total, onExit }: { title: string | null; total: number; onExit: () => void }) {
  return (
    <main className="mx-auto flex h-full max-w-lg flex-col items-center justify-center gap-6 px-6 text-center">
      <div className="grid h-28 w-28 place-items-center rounded-full bg-good-bg text-6xl" aria-hidden>★</div>
      <h1 className="text-5xl font-semibold">All done!</h1>
      <p className="text-xl text-muted">You finished all {total} questions{title ? ` in “${title}”` : ""}. Great work.</p>
      <button onClick={onExit} className="h-16 rounded-2xl bg-blue px-10 text-xl font-semibold text-white">Back to my homework</button>
    </main>
  );
}

function CameraProblem({ state, onRetry, onSample }: { state: string; onRetry: () => void; onSample: () => void }) {
  const msg =
    state === "starting" ? "Starting the camera…"
    : state === "denied" ? "Drishti needs the camera. Allow it in your browser settings, then try again."
    : "No camera found. Open Drishti over https or on localhost.";
  return (
    <div className="absolute inset-0 grid place-items-center bg-ink/90 p-8 text-center text-white">
      <div className="space-y-4">
        <p className="text-xl">{msg}</p>
        {state !== "starting" && (
          <div className="flex flex-col items-center gap-3">
            <button onClick={onRetry} className="h-14 rounded-2xl bg-white px-8 text-lg font-semibold text-ink">Try again</button>
            <button onClick={onSample} className="text-white/80 underline">Try it with a sample notebook</button>
          </div>
        )}
      </div>
    </div>
  );
}

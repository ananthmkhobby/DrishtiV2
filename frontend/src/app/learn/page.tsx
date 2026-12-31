"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getStationId, getToken, revealAnswer, setStation } from "@/lib/api";
import { LocalNotebook } from "./LocalNotebook";
import { useLiveCoach } from "@/hooks/useLiveCoach";
import { Prompter } from "@/components/Prompter";
import type { StepView } from "@/lib/coach";

export default function LearnPage() {
  const router = useRouter();
  const [stationId, setStationId] = useState<string | null>(null);

  useEffect(() => {
    const token = getToken("station");
    const id = getStationId();
    if (!token || !id) router.replace("/");
    // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage is only readable after mount
    else setStationId(id);
  }, [router]);

  if (!stationId) return null;
  return <Learn stationId={stationId} onExit={() => { setStation(null, null); router.replace("/"); }} />;
}

function Learn({ stationId, onExit }: { stationId: string; onExit: () => void }) {
  // A concept opens on its lesson (until the first question is solved); null = not known yet. No looking while it's open.
  const [lessonOpen, setLessonOpen] = useState<boolean | null>(null);
  const { camera, coach, looking, note, reading, frameUrl, progress, applyProgress, error, authLost, askHint, checkNow, goNext } = useLiveCoach(stationId, lessonOpen === false);
  const { videoRef, state, retry, startSample } = camera;
  const lesson = progress?.kind === "concept" ? progress.lesson : null;

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the first progress decides where a concept opens
    if (progress && lessonOpen === null) setLessonOpen(!!lesson && progress.solved === 0);
  }, [progress, lesson, lessonOpen]);

  useEffect(() => {
    if (authLost) onExit();
  }, [authLost, onExit]);

  const [showRead, setShowRead] = useState(false);
  const [shown, setShown] = useState<{ answer: string; steps: string[] } | null>(null);
  const [revealError, setRevealError] = useState("");
  const reveal = async () => {
    setRevealError("");
    try { setShown(await revealAnswer(stationId)); } catch (e) { setRevealError(e instanceof Error ? e.message : "Couldn't show it."); }
  };
  const next = () => { setShown(null); void goNext(); };

  if (progress?.done && !shown) return <AllDone title={progress.homework_title} total={progress.total} onExit={onExit} />;

  if (lesson && lessonOpen) return <Lesson title={progress?.homework_title ?? null} text={lesson} onReady={() => setLessonOpen(false)} onExit={onExit} />;

  const question = (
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
      <p className="mt-3 text-2xl leading-snug font-semibold">{progress?.question_text ?? "Getting your question…"}</p>
    </div>
  );
  if (progress?.local_homework_scan) {
    if (shown) return (
      <main className="mx-auto flex h-full max-w-xl flex-col gap-4 p-4">
        {question}
        <AnswerCard shown={shown} onNext={next} last={progress.solved >= progress.total - 1} />
        <button onClick={onExit} className="underline">Stop for now</button>
      </main>
    );
    return (
      <LocalNotebook stationId={stationId} onExit={onExit}
        progress={progress} onProgress={applyProgress}
        onReveal={progress.local_homework_grading && progress.can_reveal ? reveal : undefined}
        onNext={progress.question_done || progress.total - progress.solved > 1 ? goNext : undefined}
        onLesson={lesson ? () => setLessonOpen(true) : undefined} error={revealError || error}>
        {question}
      </LocalNotebook>
    );
  }

  const last = !!progress && progress.solved >= progress.total - 1;
  return (
    <main className="flex h-full flex-col gap-4 p-4 landscape:flex-row">
      <div className="flex min-h-0 flex-[3] flex-col gap-3">
        {question}
        <div className="relative min-h-0 flex-1 overflow-hidden rounded-3xl bg-ink">
          <video ref={videoRef} playsInline muted className="h-full w-full object-contain" />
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
      </div>

      {showRead && <ReadPanel steps={reading} frameUrl={frameUrl} looking={looking} onClose={() => setShowRead(false)} />}
      <div className="flex min-h-0 flex-[2] flex-col gap-3">
        {shown ? (
          <AnswerCard shown={shown} onNext={next} last={last} />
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

function AnswerCard({ shown, onNext, last }: { shown: { answer: string; steps: string[] }; onNext: () => void; last: boolean }) {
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
    state === "idle" || state === "starting" ? "Starting the camera…"
    : state === "denied" ? "Drishti needs the camera. Allow it in your browser settings, then try again."
    : "No camera found. Open Drishti over https or on localhost.";
  return (
    <div className="absolute inset-0 grid place-items-center bg-ink/90 p-8 text-center text-white">
      <div className="space-y-4">
        <p className="text-xl">{msg}</p>
        {state !== "idle" && state !== "starting" && (
          <div className="flex flex-col items-center gap-3">
            <button onClick={onRetry} className="h-14 rounded-2xl bg-white px-8 text-lg font-semibold text-ink">Try again</button>
            <button onClick={onSample} className="text-white/80 underline">Try it with a sample notebook</button>
          </div>
        )}
      </div>
    </div>
  );
}

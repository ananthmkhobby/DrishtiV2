"use client";
import { Camera, ScanLine } from "lucide-react";
import { useCallback, useEffect, useEffectEvent, useRef, useState, type ReactNode } from "react";
import { autoRead } from "./autoRead";
import { photograph } from "@/lib/notebook";
import { useCamera } from "@/hooks/useCamera";
import { ApiError, gradeHomework, scanHomework, type PageScan, type Progress } from "@/lib/api";

type Props = {
  children: ReactNode;
  stationId: string;
  progress: Progress;
  onProgress: (progress: Progress) => void;
  onReveal?: () => void;
  onExit: () => void;
  onNext?: () => void;
  onLesson?: () => void;
  error: string | null;
};

// Remember the child's choice across questions. Only an explicit Next after a
// successful automatic check starts the camera for the next question.
export function LocalNotebook(props: Props) {
  const [automatic, setAutomatic] = useState(true);
  const [previous, setPrevious] = useState<string>();
  return <NotebookQuestion {...props} key={props.progress.question_id}
    automatic={automatic && props.progress.can_grade_locally} setAutomatic={setAutomatic}
    previous={previous} remember={setPrevious} />;
}

function NotebookQuestion({
  children, stationId, progress, onProgress, onReveal, onExit, onNext, onLesson, error,
  automatic, setAutomatic, previous, remember,
}: Props & {
  automatic: boolean;
  setAutomatic: (enabled: boolean) => void;
  previous?: string;
  remember: (answer?: string) => void;
}) {
  const graded = progress.can_grade_locally;
  const finished = progress.local_homework_grading && progress.question_done;
  const [priorAnswer] = useState(previous);
  // Consume the request once, so a later question change from polling can't restart the camera.
  useEffect(() => remember(undefined), [remember]);
  const [resume] = useState(() => automatic && !!priorAnswer && !finished && !document.hidden);
  const { videoRef, state, retry, stop } = useCamera({ autoStart: resume, facing: "environment" });
  const live = state === "ready";
  const autoRequest = useRef<AbortController | null>(null);
  const [status, setStatus] = useState("");
  const [correctValue, setCorrectValue] = useState<string>();
  const canvas = useRef<HTMLCanvasElement>(null);
  const request = useRef<AbortController | null>(null);
  const [reading, setReading] = useState(false);
  const [result, setResult] = useState<PageScan | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [answer, setAnswer] = useState("");
  const [checking, setChecking] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const submission = useRef<string | null>(null);
  const leave = useEffectEvent(onExit);
  const questionId = progress.question_id;
  useEffect(() => {
    if (!automatic || !live || !questionId || !videoRef.current || finished) return;
    const controller = new AbortController();
    autoRequest.current = controller;
    autoRead({
      video: videoRef.current, stationId, questionId, previousAnswer: priorAnswer,
      signal: controller.signal, onStatus: setStatus,
      onRead(scan) {
        setResult(scan);
        setAnswer(scan.lines.at(-1)?.text ?? "");
        submission.current = null;
      },
      onGrade(grade, value) {
        setFeedback(grade.correct ? grade.message : `I checked ${value}. ${grade.message}`);
        if (grade.correct) {
          setCorrectValue(value);
          controller.abort();
          stop();
        }
        onProgress(grade.progress);
      },
      onError(e) {
        controller.abort();
        stop();
        if (e instanceof ApiError && e.status === 401) return leave();
        setProblem(e instanceof ApiError ? e.message : "I lost the connection. Start the camera to try again.");
      },
    });
    return () => controller.abort();
  }, [automatic, live, questionId, videoRef, stationId, finished, onProgress, stop, priorAnswer]);

  const pause = useCallback(() => {
    autoRequest.current?.abort();
    stop();
  }, [stop]);

  useEffect(() => {
    if (finished) pause();
  }, [finished, pause]);

  useEffect(() => {
    const hide = () => { if (document.hidden) pause(); };
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("pagehide", pause);
    return () => {
      request.current?.abort();
      document.removeEventListener("visibilitychange", hide);
      window.removeEventListener("pagehide", pause);
    };
  }, [pause]);

  function start() {
    setResult(null);
    setStatus("");
    setProblem(null);
    setFeedback(null);
    submission.current = null;
    if (canvas.current) canvas.current.width = 0;
    void retry();
  }

  async function scan() {
    const video = videoRef.current;
    const page = canvas.current;
    if (!video || !page || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setReading(true);
    try {
      const photo = photograph(video, page);
      stop();
      const jpeg = await photo;
      if (controller.signal.aborted) return;
      const pageScan = await scanHomework(stationId, jpeg, controller.signal);
      setResult(pageScan);
      setAnswer(pageScan.lines.at(-1)?.text ?? "");
    } catch (e) {
      if (controller.signal.aborted) return;
      if (e instanceof ApiError && e.status === 401) return onExit();
      setProblem(e instanceof ApiError ? e.message : "I couldn’t read your page. Try another scan.");
    } finally {
      stop();
      request.current = null;
      setReading(false);
    }
  }

  async function check() {
    if (!progress.question_id || checking || !answer.trim()) return;
    setChecking(true);
    setProblem(null);
    try {
      submission.current ??= crypto.randomUUID();
      const grade = await gradeHomework(stationId, progress.question_id, answer.trim(), submission.current);
      setFeedback(grade.message);
      onProgress(grade.progress);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return onExit();
      setProblem(e instanceof ApiError ? e.message : "I couldn’t reach the reader. Try checking again.");
    } finally {
      setChecking(false);
    }
  }

  const starting = state === "starting";
  const captured = !automatic && (!!result || reading || !!problem);
  const cameraHelp = state === "denied" ? "Allow camera access in your browser, then try again."
    : state === "unavailable" ? "I can’t open the camera. Close other camera apps and try again."
    : starting ? "Allow the camera to see your notebook." : "Camera off";

  return (
    <main className="mx-auto flex h-full max-w-7xl flex-col gap-4 overflow-auto p-4 landscape:flex-row">
      <section className="flex min-w-0 flex-col gap-3 landscape:flex-[3]">
        {children}
        <div className="relative min-h-48 flex-1 overflow-hidden rounded-3xl bg-ink portrait:aspect-video">
          <video ref={videoRef} aria-label="Notebook camera" playsInline muted hidden={!live && !starting} className="absolute inset-0 h-full w-full object-contain" />
          <canvas ref={canvas} aria-label="Your scanned page" hidden={!captured} className="absolute inset-0 h-full w-full object-contain" />
          {!live && !captured && (
            <div role="status" className="absolute inset-0 grid place-content-center justify-items-center gap-3 p-6 text-center text-white">
              <Camera size={36} aria-hidden />{cameraHelp}
            </div>
          )}
        </div>
        <div className="flex gap-3">
          {!starting && !finished && !(automatic && live) && (
            <button disabled={reading || checking} onClick={live ? scan : start} className="flex min-h-14 flex-1 items-center justify-center gap-2 rounded-2xl bg-blue px-4 text-xl font-semibold text-white disabled:opacity-60">
              {live ? <ScanLine aria-hidden /> : <Camera aria-hidden />}
              {reading ? "Reading…" : live ? "Scan page" : captured ? "Scan again" : "Start camera"}
            </button>
          )}
          {(live || starting) && <button className="min-h-14 rounded-2xl border border-line bg-card px-4 font-semibold" onClick={pause}>Stop camera</button>}
          {graded && !finished && (
            <label className="flex min-h-14 flex-1 items-center justify-center gap-2 rounded-2xl bg-card px-3 font-semibold ring-1 ring-line">
              <input type="checkbox" checked={automatic} disabled={reading || checking || starting}
                className="size-5 accent-blue" onChange={() => {
                  autoRequest.current?.abort();
                  setAutomatic(!automatic);
                  setStatus("");
                  setProblem(null);
                  setFeedback(null);
                  setResult(null);
                }} />
              Auto scan &amp; grade
            </label>
          )}
        </div>
      </section>
      <section className="flex min-w-0 flex-col gap-3 landscape:flex-[2]">
        <div className="flex-1 overflow-auto rounded-3xl bg-card p-5 ring-1 ring-line" aria-live="polite">
          <span className="rounded-full bg-blue/10 px-3 py-1 text-sm font-semibold text-blue">{graded ? "Local grading" : "Local scan · No grading"}</span>
          <h2 className="my-3 text-2xl font-semibold">{finished ? "Question complete" : result ? "What I read" : reading ? "Reading your page…" : "Show your work"}</h2>
          {automatic && !finished && (
            <p className="text-lg text-muted">{live
              ? status || "Hold one answer still in good light."
              : "Start the camera and show one final number or equation. I’ll check it after two matching reads."}</p>
          )}
          {progress.local_homework_grading && !graded && !finished && (
            <p className="mb-3 text-muted">I can read this page, but this question needs a grown-up to check it.</p>
          )}
          {result ? (
            <>
              {!automatic && !finished && <p className="text-muted">Does this match your notebook?</p>}
              <ol className="mt-4 space-y-3">
                {result.lines.map((line, i) => (
                  <li key={i} className="rounded-2xl bg-paper p-4">
                    <p className="text-2xl font-semibold break-words">{line.text}</p>
                    <p className="mt-1 text-sm text-muted">{Math.round(line.conf * 100)}% reading confidence</p>
                  </li>
                ))}
              </ol>
            </>
          ) : !automatic && !problem && !reading && !finished && (
            <p className="text-lg text-muted">Write on paper. Hold it still in good light, then tap <strong>Scan page</strong>.</p>
          )}
          {finished && correctValue && onNext && (
            <p className="mt-4 text-muted">Next question will start the camera again.</p>
          )}
          {feedback && (
            <p className={`mt-4 rounded-2xl p-4 font-semibold ${finished ? "bg-good-bg text-good" : "bg-check-bg text-ink"}`}>{feedback}</p>
          )}
          {!automatic && graded && result && !finished && (
            <form className="mt-4 space-y-2" onSubmit={(e) => { e.preventDefault(); void check(); }}>
              <label htmlFor="answer" className="block font-semibold">Your final answer</label>
              <input id="answer" autoComplete="off" maxLength={160} disabled={checking} value={answer}
                onChange={(e) => {
                  setAnswer(e.target.value);
                  setFeedback(null);
                  setProblem(null);
                  submission.current = null;
                }}
                className="w-full rounded-xl border border-line px-4 py-3 text-xl" />
              <p className="text-sm text-muted">Fix any reading mistakes before you check.</p>
              <button disabled={checking || !!feedback || !answer.trim()} className="min-h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white disabled:opacity-50">
                {checking ? "Checking…" : "Check answer"}
              </button>
            </form>
          )}
          {problem && <p role="alert" className="mt-3 text-wrong">{problem}</p>}
          <p className="mt-5 border-t border-line pt-3 text-sm text-muted">Photos aren’t saved. {graded ? "Checking saves your final answer and result locally." : "Scans don’t change your progress."}</p>
        </div>
        {error && <p role="alert" className="text-wrong">{error}</p>}
        {onReveal && !finished && <button disabled={checking || reading} onClick={() => { pause(); onReveal(); }} className="underline">Show me the answer</button>}
        {onNext && <button disabled={reading || checking} onClick={() => { pause(); remember(correctValue); onNext(); }} className="min-h-12 rounded-2xl bg-card font-semibold text-blue ring-1 ring-line">{graded && !finished ? "Skip for now" : "Next question"}</button>}
        {onLesson && <button disabled={checking} onClick={() => { pause(); onLesson(); }} className="underline">Read the lesson again</button>}
        <button onClick={() => { pause(); onExit(); }} className="min-h-10 text-muted underline">Stop for now</button>
      </section>
    </main>
  );
}

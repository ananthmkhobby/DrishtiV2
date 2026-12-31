"use client";
import { useState } from "react";
import { answerEvent, ApiError, type EventFeedback, type JobsState } from "@/lib/api";

const FACE = { 2: { icon: "🌟", title: "Great thinking!" }, 1: { icon: "👍", title: "That could work" }, 0: { icon: "💡", title: "Let's think about that" } } as const;

/**
 * Something real-life happens on the way (a red signal, too much change, a stranger asking questions). The child chooses what to do.
 * No choice ends the job or is shown as a mark: every one gets its own kind feedback, the best one is explained, and there is a lesson.
 */
export function SituationCard({ childId, jobId, stage, situation, onDone, onClose }: {
  childId: string; jobId: string; stage: number;
  situation: { title: string; scene: string; options: string[] };
  onDone: (s: JobsState) => void; onClose: () => void;
}) {
  const [fb, setFb] = useState<EventFeedback | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function choose(i: number) {
    if (busy || fb) return;
    setBusy(true); setError(""); setPicked(i);
    try { setFb(await answerEvent(childId, jobId, stage, i)); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Can't reach the street. Try again in a moment."); setPicked(null); }
    finally { setBusy(false); }
  }

  const face = fb ? FACE[fb.score] : null;
  return (
    <div className="absolute inset-0 z-20 grid place-items-center bg-[#1e1a28]/75 p-2 sm:p-4" role="dialog" aria-label={situation.title}>
      <div className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-3xl bg-card shadow-2xl">
        <header className="flex items-center gap-3 border-b border-line bg-[#8a5cd6] px-4 py-3 text-white">
          <span className="text-3xl" aria-hidden>👀</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xl leading-tight font-extrabold">{situation.title}</p>
            <p className="text-sm font-semibold opacity-85">Something happens on your delivery</p>
          </div>
          <button onClick={onClose} className="shrink-0 rounded-xl bg-white/80 px-3 py-2 text-sm font-bold text-[#1e1a28]">Back to the street</button>
        </header>
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          <p className="rounded-2xl bg-paper px-4 py-3 text-xl leading-snug ring-1 ring-line">{situation.scene}</p>
          {error && <p role="alert" className="rounded-xl bg-check-bg px-4 py-3 text-center text-check">{error}</p>}
          {!fb ? (
            <>
              <p className="text-sm font-bold tracking-wide text-muted uppercase">What do you do?</p>
              <div className="grid gap-2" role="group" aria-label="What do you do?">
                {situation.options.map((o, i) => (
                  <button key={i} onClick={() => void choose(i)} disabled={busy}
                    className={`min-h-14 rounded-2xl bg-paper px-4 py-3 text-left text-lg font-semibold ring-1 ring-line active:bg-[#f6c63a]/40 disabled:opacity-60 ${picked === i ? "ring-2 ring-[#8a5cd6]" : ""}`}>
                    <span className="mr-2 inline-grid h-7 w-7 place-items-center rounded-full bg-white text-sm ring-1 ring-line" aria-hidden>{String.fromCharCode(65 + i)}</span>{o}
                  </button>
                ))}
              </div>
            </>
          ) : (
            <div className="space-y-3 rounded-2xl bg-paper p-5">
              <p className="text-center text-5xl" aria-hidden>{face?.icon}</p>
              <h2 className="text-center text-2xl font-semibold">{face?.title}</h2>
              <p className="text-lg">{fb.message}</p>
              {fb.score < 2 && <p className="rounded-xl bg-white p-3 text-lg ring-1 ring-line"><b>A better choice:</b> {fb.best}</p>}
              <p className="rounded-xl bg-[#e9efff] p-3 text-lg text-[#1f3a7a]"><span aria-hidden>💡 </span>{fb.lesson}</p>
              <button onClick={() => onDone(fb.state)} autoFocus className="h-14 w-full rounded-2xl bg-blue text-xl font-semibold text-white">Continue the delivery</button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

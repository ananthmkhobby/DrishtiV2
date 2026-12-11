import type { Coach, Tone } from "@/lib/coach";

const TONE: Record<Tone, { bar: string; chip: string; label: string }> = {
  idle: { bar: "bg-line", chip: "bg-paper text-muted", label: "Ready" },
  working: { bar: "bg-blue", chip: "bg-paper text-blue", label: "Looking" },
  good: { bar: "bg-good", chip: "bg-good-bg text-good", label: "On track" },
  check: { bar: "bg-check", chip: "bg-check-bg text-check", label: "Check" },
  retake: { bar: "bg-muted", chip: "bg-paper text-muted", label: "Adjust" },
  done: { bar: "bg-good", chip: "bg-good-bg text-good", label: "Solved" },
  help: { bar: "bg-wrong", chip: "bg-wrong-bg text-wrong", label: "Grown-up" },
};

const MARK = {
  ok: { icon: "✓", cls: "bg-good-bg text-good" },
  wrong: { icon: "!", cls: "bg-wrong-bg text-wrong" },
  pending: { icon: "·", cls: "bg-paper text-muted" },
} as const;

export function Prompter({ coach, looking, note, onHint, onCheck, onNext, lastQuestion }: {
  coach: Coach; looking: boolean; note: string | null; onHint: () => void; onCheck: () => void; onNext: () => void; lastQuestion: boolean;
}) {
  const t = TONE[coach.tone];
  return (
    <section aria-live="polite" className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-3xl bg-card shadow-sm ring-1 ring-line">
      <div className={`h-1.5 transition-colors ${t.bar}`} />
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-5">
        <div className="flex items-center gap-3">
          <span className={`rounded-full px-3 py-1 text-sm font-semibold ${t.chip}`}>{t.label}</span>
          {looking && <span className="flex items-center gap-2 text-sm text-blue"><span className="h-2 w-2 animate-pulse rounded-full bg-blue" aria-hidden />Looking…</span>}
        </div>
        {note && <p className="rounded-xl bg-paper px-3 py-2 text-muted">{note}</p>}

        <h2 className="text-3xl leading-tight font-semibold">{coach.headline}</h2>
        {coach.detail && <p className="text-lg text-muted">{coach.detail}</p>}

        {coach.question && (
          <div className="rounded-2xl bg-check-bg p-4">
            <p className="text-sm font-semibold text-check">Think about this</p>
            <p className="mt-1 text-xl">{coach.question}</p>
          </div>
        )}
        {coach.hint && (
          <div className="rounded-2xl bg-paper p-4 ring-1 ring-line">
            <p className="text-sm font-semibold text-muted">Hint</p>
            <p className="mt-1 text-xl">{coach.hint}</p>
          </div>
        )}

        {coach.steps.length > 0 && (
          <ol className="space-y-2">
            {coach.steps.map((s, i) => (
              <li key={i} className="flex items-start gap-3">
                <span className={`mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full text-sm font-bold ${MARK[s.mark].cls}`}>
                  {MARK[s.mark].icon}
                </span>
                <span className={`text-lg break-words ${s.mark === "wrong" ? "font-semibold" : ""}`}>{s.text}</span>
              </li>
            ))}
          </ol>
        )}
      </div>

      {(coach.canAskHint || coach.tone === "check" || coach.tone === "done" || coach.tone === "help") && (
        <div className="flex gap-3 border-t border-line p-4">
          {coach.tone === "done" ? (
            <button onClick={onNext} className="h-16 flex-1 rounded-2xl bg-good text-xl font-semibold text-white active:opacity-80">
              {lastQuestion ? "Finish" : "Next question"}
            </button>
          ) : (
            <>
              {coach.canAskHint && (
                <button onClick={onHint} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white active:opacity-80">
                  Give me a hint
                </button>
              )}
              {coach.tone === "check" && !coach.canAskHint && (
                <button onClick={onCheck} className="h-14 flex-1 rounded-2xl bg-blue text-lg font-semibold text-white active:opacity-80">
                  Check again
                </button>
              )}
              <button onClick={onNext} className="h-14 rounded-2xl bg-card px-5 text-lg font-semibold text-muted ring-1 ring-line active:opacity-80">
                Skip
              </button>
            </>
          )}
        </div>
      )}
    </section>
  );
}

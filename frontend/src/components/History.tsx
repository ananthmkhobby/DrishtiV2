"use client";
import { useEffect, useState } from "react";
import { ApiError, kidHistory, kidHistoryDetail, type Child, type HistoryDetail, type HistoryItem, type HistoryQuestion } from "@/lib/api";

const HOW: Record<string, string> = {
  alone: "You did this on your own ⭐", self_fixed: "You spotted a slip and fixed it yourself 💪",
  after_hint: "You got there with a hint", answer_shown: "You looked at the answer",
};

function when(iso: string): string {
  const d = new Date(iso);
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

/** The child's past homework and concepts, to look back at before a test. Opens one to see their own work and the answers. */
export function History({ child, onLost, onAsk }: { child: Child; onLost: (e: unknown) => void; onAsk: (material: string, message: string) => void }) {
  const [items, setItems] = useState<HistoryItem[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    kidHistory(child.id).then((r) => setItems(r.items)).catch((e) => { onLost(e); setError("I couldn't load your past work."); setItems([]); });
  }, [child.id, onLost]);

  if (open) return <Detail child={child} id={open} onBack={() => setOpen(null)} onLost={onLost} onAsk={onAsk} />;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {error && <p role="alert" className="text-wrong">{error}</p>}
      {items === null && <p className="text-muted">Looking through your notebook…</p>}
      {items?.length === 0 && !error && <p className="text-xl text-muted">Nothing here yet. Finish some homework and it will show up so you can look back at it.</p>}
      <ul className="space-y-3 overflow-y-auto">
        {items?.map((h) => (
          <li key={h.homework_id}>
            <button onClick={() => setOpen(h.homework_id)} className="w-full rounded-3xl bg-card p-5 text-left ring-1 ring-line active:opacity-70">
              <div className="flex items-baseline justify-between gap-3">
                <p className="truncate text-xl font-semibold">{h.title}</p>
                <span className="shrink-0 text-sm text-muted">{when(h.last_worked)}</span>
              </div>
              <p className="text-muted">{h.kind === "concept" ? "Learn · " : ""}{h.subject}</p>
              <p className="mt-2">{h.summary}</p>
              {h.revisit > 0 && <p className="mt-2 inline-block rounded-full bg-paper px-3 py-1 text-sm font-semibold text-blue">👀 {h.revisit} to look at again</p>}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Detail({ child, id, onBack, onLost, onAsk }: { child: Child; id: string; onBack: () => void; onLost: (e: unknown) => void; onAsk: (material: string, message: string) => void }) {
  const [d, setD] = useState<HistoryDetail | null>(null);
  const [error, setError] = useState("");
  const [onlyRevisit, setOnlyRevisit] = useState(false);

  useEffect(() => {
    kidHistoryDetail(child.id, id).then(setD).catch((e) => { onLost(e); setError(e instanceof ApiError ? e.message : "I couldn't open that one."); });
  }, [child.id, id, onLost]);

  const needsLook = (q: HistoryQuestion) => q.state === "working" || q.how === "after_hint" || q.how === "answer_shown";
  const shown = d?.questions.filter((q) => !onlyRevisit || needsLook(q)) ?? [];

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <button onClick={onBack} className="self-start text-muted underline">← All my work</button>
      {error && <p role="alert" className="text-wrong">{error}</p>}
      {d && (
        <>
          <div>
            <h2 className="text-2xl font-semibold">{d.title}</h2>
            <p className="text-muted">{d.summary}</p>
          </div>
          {d.lesson && (
            <section className="rounded-3xl bg-card p-5 ring-1 ring-line">
              <h3 className="mb-1 text-lg font-semibold">📖 The lesson</h3>
              <p className="whitespace-pre-line">{d.lesson}</p>
            </section>
          )}
          <label className="flex items-center gap-2 text-muted">
            <input type="checkbox" checked={onlyRevisit} onChange={(e) => setOnlyRevisit(e.target.checked)} className="size-5" />
            Only show what I should look at again
          </label>
          <ol className="space-y-3 overflow-y-auto">
            {shown.length === 0 && <p className="text-muted">Nothing to look at again. Well done!</p>}
            {shown.map((q) => <Question key={q.question_id} q={q} n={d.questions.indexOf(q) + 1} onAsk={() => onAsk(materialFor(d.title, q), EXPLAIN)} />)}
          </ol>
        </>
      )}
    </div>
  );
}

// What the buddy is told. Only finished questions get this: for one the child is still working on, buddy must not
// explain the answer away (the Homework hints are there for that), so the button is not offered.
const EXPLAIN = "(I want to understand this question from my homework. Explain it step by step in simple words, using what I wrote, then tell me what to remember.)";

function materialFor(title: string | null, q: HistoryQuestion): string {
  return [
    title ? `Homework: ${title}` : "", `Question: ${q.text}`,
    q.my_steps.length ? `What the child wrote:\n${q.my_steps.join("\n")}` : "",
    q.answer ? `Correct answer: ${q.answer}` : "",
    q.review?.full_answer?.length ? `How to do it:\n${q.review.full_answer.join("\n")}` : "",
    q.review?.mistake ? `What went wrong: ${q.review.mistake}` : "",
    q.review?.tip ? `Tip: ${q.review.tip}` : "",
    q.struggled_with.length ? `Mistakes that came up: ${q.struggled_with.join(", ")}` : "",
  ].filter(Boolean).join("\n\n");
}

function Question({ q, n, onAsk }: { q: HistoryQuestion; n: number; onAsk: () => void }) {
  const done = q.state === "solved" || q.state === "answer_shown";
  return (
    <li>
      <details className="rounded-3xl bg-card p-5 ring-1 ring-line" open={!done}>
        <summary className="flex cursor-pointer list-none items-start gap-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-paper font-semibold">{n}</span>
          <span className="min-w-0 flex-1 text-lg font-medium">{q.text}</span>
          <span className={`shrink-0 rounded-full px-3 py-1 text-sm font-semibold ${q.state === "solved" ? "bg-good-bg text-good" : "bg-paper text-blue"}`}>
            {q.state === "solved" ? "Done ✓" : q.state === "answer_shown" ? "Saw answer" : q.state === "working" ? "Not finished" : "Not started"}
          </span>
        </summary>
        <div className="mt-4 space-y-3">
          {q.how && <p className="text-muted">{HOW[q.how]}{q.tries > 1 ? ` · ${q.tries} tries` : ""}</p>}
          {q.my_steps.length > 0 && (
            <div>
              <p className="text-sm font-semibold uppercase tracking-wide text-muted">What I wrote</p>
              <pre className="mt-1 whitespace-pre-wrap rounded-2xl bg-paper p-3 font-mono text-base">{q.my_steps.join("\n")}</pre>
            </div>
          )}
          {q.answer && (
            <div>
              <p className="text-sm font-semibold uppercase tracking-wide text-muted">The answer</p>
              <p className="mt-1 rounded-2xl bg-good-bg p-3 text-lg font-semibold text-good">{q.answer}</p>
            </div>
          )}
          {q.review?.full_answer && q.review.full_answer.length > 0 && (
            <div>
              <p className="text-sm font-semibold uppercase tracking-wide text-muted">How to do it</p>
              <ol className="mt-1 list-decimal space-y-1 pl-6">{q.review.full_answer.map((s, i) => <li key={i}>{s}</li>)}</ol>
            </div>
          )}
          {q.review?.mistake && <p><span className="font-semibold">What tripped me up: </span>{q.review.mistake}</p>}
          {q.review?.tip && <p className="rounded-2xl bg-paper p-3">💡 {q.review.tip}</p>}
          {q.struggled_with.length > 0 && <p className="text-muted">Watch out for: {q.struggled_with.join(", ")}</p>}
          {done
            ? <button onClick={onAsk} className="rounded-full bg-blue px-5 py-3 text-lg font-semibold text-white active:opacity-80">🦊 Ask buddy to explain</button>
            : q.state === "working" && <p className="text-muted">You hadn&rsquo;t finished this one. Try it again from the Homework list. Once it&rsquo;s done, buddy can explain it.</p>}
        </div>
      </details>
    </li>
  );
}

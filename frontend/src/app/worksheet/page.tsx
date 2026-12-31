"use client";
import { useEffect, useState } from "react";
import { getWorksheet, type Worksheet } from "@/lib/api";

const TYPE_LABEL: Record<string, string> = { objective: "Objective", subjective: "Written answer", reasoning: "Reasoning", application: "Application" };
const LETTERS = "ABCDE";

/** A worksheet the AI wrote, laid out to read or print (Save as PDF from the print dialog). The answer key is a switch and prints on its own page. */
export default function WorksheetPage() {
  const [w, setW] = useState<Worksheet | null>(null);
  const [error, setError] = useState("");
  const [answers, setAnswers] = useState(false);
  const [tags, setTags] = useState(true);

  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("id");
    (id ? getWorksheet(id) : Promise.reject(new Error("no id"))).then(setW).catch(() => setError("I couldn't open that worksheet. Sign in to the parent area first, then open it again."));
  }, []);

  if (error) return <main className="mx-auto max-w-2xl p-8 text-lg">{error}</main>;
  if (!w) return <main className="mx-auto max-w-2xl p-8 text-muted">Opening…</main>;
  const qs = w.questions ?? [];
  const total = qs.reduce((n, q) => n + q.marks, 0);
  const sections = qs.reduce<{ name: string; items: typeof qs }[]>((acc, q) => {
    const name = q.section || "";
    const last = acc[acc.length - 1];
    if (last && last.name === name) last.items.push(q); else acc.push({ name, items: [q] });
    return acc;
  }, []);

  return (
    <main className="mx-auto max-w-3xl bg-white p-6 text-ink sm:p-10 print:p-0">
      <style>{`@media print { .no-print { display: none !important; } .break-before { break-before: page; } body { background: #fff; } }`}</style>
      <div className="no-print mb-6 flex flex-wrap items-center gap-3 rounded-2xl bg-card p-3 ring-1 ring-line">
        <button onClick={() => window.print()} className="h-11 rounded-xl bg-blue px-5 font-semibold text-white active:opacity-80">Print or save as PDF</button>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={answers} onChange={(e) => setAnswers(e.target.checked)} className="size-4" /> Show answers</label>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={tags} onChange={(e) => setTags(e.target.checked)} className="size-4" /> Show Bloom&apos;s level and skills</label>
      </div>

      <header className="border-b-2 border-ink pb-3">
        <h1 className="text-2xl font-bold tracking-tight">{w.title}</h1>
        <p className="mt-1 text-sm text-muted">{w.subject}{w.grade ? ` · Grade ${w.grade}` : ""}{w.chapter ? ` · ${w.chapter}` : ""} · {qs.length} questions · {total} marks</p>
        <p className="mt-3 text-sm">Name: ______________________ &nbsp;&nbsp; Date: ______________ &nbsp;&nbsp; Marks: ______ / {total}</p>
      </header>

      <div className="mt-6 space-y-6">
        {sections.map((s, i) => (
          <section key={i} className="space-y-5">
            {s.name && <h2 className="text-lg font-bold uppercase tracking-wide">{s.name}</h2>}
            {s.items.map((q) => (
              <article key={q.n} className="break-inside-avoid">
                <p className="text-[17px] leading-snug"><b>{q.n}.</b> {q.text} <span className="whitespace-nowrap text-sm text-muted">[{q.marks} {q.marks === 1 ? "mark" : "marks"}]</span></p>
                {q.options.length > 0 && (
                  <ol className="mt-2 grid gap-1 pl-6 sm:grid-cols-2">
                    {q.options.map((o, j) => <li key={j} className="list-none text-[16px]"><b>({LETTERS[j]})</b> {o.replace(/^\(?[A-Ea-e][).:]\s+/, "")}</li>)}
                  </ol>
                )}
                {q.type !== "objective" && <div className="mt-3 h-14 border-b border-dashed border-line" aria-hidden />}
                {tags && (
                  <p className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="rounded-full bg-blue/10 px-2 py-0.5 font-semibold text-blue">{TYPE_LABEL[q.type] ?? q.type}</span>
                    <span className="rounded-full bg-good/10 px-2 py-0.5 font-semibold capitalize text-good">Bloom: {q.bloom}</span>
                    {q.skills.map((t) => <span key={t} className="rounded-full bg-paper px-2 py-0.5 text-muted ring-1 ring-line">{t}</span>)}
                  </p>
                )}
                {answers && <p className="mt-2 rounded-lg bg-good/10 px-3 py-2 text-[15px]"><b>Answer:</b> {q.answer}</p>}
              </article>
            ))}
          </section>
        ))}
      </div>
    </main>
  );
}

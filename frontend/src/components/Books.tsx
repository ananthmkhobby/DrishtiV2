"use client";
import { useEffect, useState } from "react";
import { listTextbooks, textbookUrl, type Child, type Textbook } from "@/lib/api";

/** The child's bookshelf: the textbooks their parent uploaded for them, read right here on the tablet. */
export function Books({ child, onLost }: { child: Child; onLost: (e: unknown) => void }) {
  const [books, setBooks] = useState<Textbook[] | null>(null);
  const [open, setOpen] = useState<{ title: string; url: string } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    listTextbooks("device", child.id).then(setBooks).catch((e) => { onLost(e); setError("I couldn't load your books."); setBooks([]); });
  }, [child.id, onLost]);
  useEffect(() => () => { if (open) URL.revokeObjectURL(open.url); }, [open]);

  async function read(b: Textbook) {
    setError("");
    try { setOpen({ title: b.title, url: await textbookUrl("device", b.id) }); }
    catch (e) { onLost(e); setError("I couldn't open that book."); }
  }

  if (open) return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex items-center gap-3">
        <button onClick={() => setOpen(null)} className="rounded-full bg-paper px-4 py-2 text-lg font-semibold">← My books</button>
        <p className="truncate text-xl font-semibold">{open.title}</p>
      </div>
      <iframe src={open.url} title={open.title} className="min-h-[60dvh] w-full flex-1 rounded-3xl bg-card ring-1 ring-line" />
    </div>
  );
  const bySubject = (books ?? []).reduce<Record<string, Textbook[]>>((m, b) => ((m[b.subject] ??= []).push(b), m), {});
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {error && <p role="alert" className="text-wrong">{error}</p>}
      {books === null && <p className="text-muted">Finding your books…</p>}
      {books?.length === 0 && !error && <p className="text-xl text-muted">No books here yet. A grown-up can add your school books from their phone.</p>}
      <div className="space-y-4 overflow-y-auto">
        {Object.entries(bySubject).map(([subject, list]) => (
          <section key={subject}>
            <h2 className="mb-2 text-lg font-semibold text-muted">{subject}</h2>
            <ul className="space-y-3">
              {list.map((b) => (
                <li key={b.id}>
                  <button onClick={() => read(b)} className="flex w-full items-center gap-4 rounded-3xl bg-card p-5 text-left ring-1 ring-line active:opacity-70">
                    <span className="text-4xl" aria-hidden>📘</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-xl font-semibold">{b.title}</span>
                      <span className="text-muted">Grade {b.grade} · {b.pages} pages</span>
                    </span>
                    <span className="text-2xl text-muted" aria-hidden>›</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

"use client";
import { useCallback, useEffect, useState } from "react";
import { deleteTextbook, listTextbooks, textbookUrl, uploadTextbook, type Textbook } from "@/lib/api";
import { Badge, Button, Empty, Field, PageHeader, Sheet, Skeleton, inputCls } from "./ui";
import type { Family, Notify } from "./shared";

const SUBJECTS = ["Maths", "Science", "English", "Hindi", "Social Studies", "Biology", "Physics", "Chemistry", "Computer"];

export function BooksView({ family, notify }: { family: Family; notify: Notify }) {
  const [books, setBooks] = useState<Textbook[] | null>(null);
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => { listTextbooks("guardian").then(setBooks).catch(() => { setBooks([]); notify("I couldn't load the books.", "wrong"); }); }, [notify]);
  useEffect(() => { load(); }, [load]);

  async function read(b: Textbook) {
    try { window.open(await textbookUrl("guardian", b.id), "_blank", "noopener"); }
    catch (e) { notify(e instanceof Error ? e.message : "Couldn't open it.", "wrong"); }
  }
  async function remove(b: Textbook) {
    if (!confirm(`Remove "${b.title}"? ${b.child_name ?? "Your children"} won't be able to read it any more.`)) return;
    try { await deleteTextbook(b.id); notify("Book removed."); load(); } catch { notify("Couldn't remove it.", "wrong"); }
  }
  const bySubject = (books ?? []).reduce<Record<string, Textbook[]>>((m, b) => ((m[b.subject] ??= []).push(b), m), {});

  return (
    <div className="space-y-6">
      <PageHeader title="Textbooks" sub="Upload your child's school books. They can read them on the tablet, and homework is matched to them."
        action={<Button icon="plus" onClick={() => setAdding(true)}>Add a book</Button>} />
      {books === null && <Skeleton className="h-40" />}
      {books?.length === 0 && <Empty icon="book" title="No books yet" body="Add the PDF of a textbook with its grade and subject. Then homework like “Exercise 12 B” can be found in it."
        action={<Button onClick={() => setAdding(true)}>Add a book</Button>} />}
      {Object.entries(bySubject).map(([subject, list]) => (
        <section key={subject} className="space-y-3">
          <h2 className="text-lg font-semibold tracking-tight">{subject}</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            {list.map((b) => (
              <article key={b.id} className="pro-card space-y-3 p-5">
                <div>
                  <h3 className="font-semibold">{b.title}</h3>
                  <p className="text-sm text-muted">Grade {b.grade}{b.publisher ? ` · ${b.publisher}` : ""} · {b.pages} pages · {b.size_mb} MB</p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Badge tone="brand">{b.child_name ?? "All children"}</Badge>
                  {!b.searchable && <Badge tone="check">Scanned: can&apos;t be searched</Badge>}
                </div>
                <div className="flex gap-2">
                  <Button variant="soft" size="sm" onClick={() => read(b)}>Read</Button>
                  <Button variant="ghost" size="sm" onClick={() => remove(b)}>Remove</Button>
                </div>
              </article>
            ))}
          </div>
        </section>
      ))}
      {adding && <AddBook family={family} notify={notify} onClose={() => setAdding(false)} onDone={() => { setAdding(false); load(); }} />}
    </div>
  );
}

function AddBook({ family, notify, onClose, onDone }: { family: Family; notify: Notify; onClose: () => void; onDone: () => void }) {
  const only = family.children.length === 1 ? family.children[0] : null;
  const [childId, setChildId] = useState(only?.id ?? "");
  const [title, setTitle] = useState("");
  const [subject, setSubject] = useState("Maths");
  const [grade, setGrade] = useState(only?.grade ?? "");
  const [publisher, setPublisher] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);

  function pickChild(id: string) {
    setChildId(id);
    const g = family.children.find((c) => c.id === id)?.grade;
    if (g) setGrade(g);
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    try {
      await uploadTextbook({ title, subject, grade, childId, publisher, file });
      notify(`Added “${title}”.`);
      onDone();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't add the book.", "wrong");
      setBusy(false);
    }
  }
  return (
    <Sheet title="Add a textbook" sub="A PDF of the school book" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Whose book is it?">
          <select className={inputCls} value={childId} onChange={(e) => pickChild(e.target.value)}>
            <option value="">All my children</option>
            {family.children.map((c) => <option key={c.id} value={c.id}>{c.name}{c.grade ? ` (Grade ${c.grade})` : ""}</option>)}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Subject">
            <select className={inputCls} value={subject} onChange={(e) => setSubject(e.target.value)}>
              {SUBJECTS.map((s) => <option key={s}>{s}</option>)}
            </select>
          </Field>
          <Field label="Grade"><input className={inputCls} value={grade} onChange={(e) => setGrade(e.target.value)} placeholder="e.g. 6" required maxLength={20} /></Field>
        </div>
        <Field label="Book title"><input className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Mathematics Grade 6" required maxLength={200} /></Field>
        <Field label="Publisher (optional)"><input className={inputCls} value={publisher} onChange={(e) => setPublisher(e.target.value)} placeholder="e.g. NCERT" maxLength={160} /></Field>
        <Field label="PDF file" hint="Up to 80 MB. A book with real text (not photos of pages) can be searched.">
          <input className={inputCls + " py-2"} type="file" accept="application/pdf,.pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required />
        </Field>
        <Button className="w-full" size="lg" disabled={busy || !file}>{busy ? "Reading the book…" : "Add book"}</Button>
      </form>
    </Sheet>
  );
}

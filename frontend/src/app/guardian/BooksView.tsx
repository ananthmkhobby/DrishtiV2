"use client";
import { useCallback, useEffect, useState } from "react";
import { deleteTextbook, deleteWorksheet, listTextbooks, listWorksheets, makeWorksheet, makeWorksheetFromModel, textbookUrl, uploadTextbook, type Textbook, type Worksheet } from "@/lib/api";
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
      <Worksheets family={family} books={books ?? []} notify={notify} />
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

const TYPE_LABEL: Record<string, string> = { objective: "Objective", subjective: "Written", reasoning: "Reasoning", application: "Application" };

/** Worksheets and practice papers the AI writes: from a chapter of an uploaded book, or modelled on a paper the parent uploads. */
function Worksheets({ family, books, notify }: { family: Family; books: Textbook[]; notify: Notify }) {
  const [list, setList] = useState<Worksheet[] | null>(null);
  const [sheet, setSheet] = useState<"chapter" | "model" | null>(null);
  const load = useCallback(() => { listWorksheets().then(setList).catch(() => setList([])); }, []);
  useEffect(() => { load(); }, [load]);
  const making = (list ?? []).some((w) => w.status === "making");
  useEffect(() => {
    if (!making) return;
    const id = setInterval(load, 4000);
    return () => clearInterval(id);
  }, [making, load]);

  async function remove(w: Worksheet) {
    if (!confirm(`Delete "${w.title}"?`)) return;
    try { await deleteWorksheet(w.id); load(); } catch { notify("Couldn't delete it.", "wrong"); }
  }
  return (
    <section className="space-y-4 border-t border-line pt-6">
      <PageHeader title="Worksheets" sub="Ask for a worksheet on any chapter of your uploaded books, or upload a sample paper and get a similar one. Each question has its type, Bloom's level and skill tags, with an answer key."
        action={<div className="flex gap-2"><Button variant="soft" onClick={() => setSheet("model")}>From a sample paper</Button><Button icon="plus" onClick={() => setSheet("chapter")}>From a chapter</Button></div>} />
      {list === null && <Skeleton className="h-24" />}
      {list?.length === 0 && <Empty icon="book" title="No worksheets yet" body="Choose a chapter, or upload a photo, PDF or Word file of a worksheet or question paper. You can also ask on WhatsApp: “make a worksheet for Science chapter 2”." />}
      <div className="grid gap-4 sm:grid-cols-2">
        {(list ?? []).map((w) => (
          <article key={w.id} className="pro-card space-y-3 p-5">
            <div>
              <h3 className="font-semibold">{w.title}</h3>
              <p className="text-sm text-muted">{w.subject}{w.grade ? ` · Grade ${w.grade}` : ""} · {w.source === "chapter" ? "From the book" : "Like your sample"}</p>
            </div>
            {w.status === "making" && <Badge tone="check" dot>Writing it… about a minute</Badge>}
            {w.status === "failed" && <p className="text-sm text-wrong" role="alert">{w.error ?? "That didn't work."}</p>}
            {w.status === "ready" && (
              <div className="flex flex-wrap gap-2">
                <Badge tone="brand">{w.question_count} questions</Badge>
                {Object.entries(w.mix ?? {}).map(([k, n]) => <Badge key={k}>{n} {TYPE_LABEL[k] ?? k}</Badge>)}
              </div>
            )}
            <div className="flex gap-2">
              {w.status === "ready" && <Button variant="soft" size="sm" onClick={() => window.open(`/worksheet?id=${w.id}`, "_blank", "noopener")}>Open and print</Button>}
              <Button variant="ghost" size="sm" onClick={() => remove(w)}>Delete</Button>
            </div>
          </article>
        ))}
      </div>
      {sheet === "chapter" && <FromChapter family={family} books={books} notify={notify} onClose={() => setSheet(null)} onDone={() => { setSheet(null); load(); }} />}
      {sheet === "model" && <FromModel family={family} notify={notify} onClose={() => setSheet(null)} onDone={() => { setSheet(null); load(); }} />}
    </section>
  );
}

function FromChapter({ family, books, notify, onClose, onDone }: { family: Family; books: Textbook[]; notify: Notify; onClose: () => void; onDone: () => void }) {
  const subjects = [...new Set(books.map((b) => b.subject))];
  const [subject, setSubject] = useState(subjects[0] ?? "Science");
  const [chapter, setChapter] = useState("");
  const [count, setCount] = useState("");
  const [childId, setChildId] = useState(family.children.length === 1 ? family.children[0].id : "");
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await makeWorksheet({ subject, chapter: chapter.trim(), count: count ? Number(count) : undefined, child_id: childId || undefined });
      notify("Writing your worksheet. It will show up here in about a minute.");
      onDone();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't start it.", "wrong");
      setBusy(false);
    }
  }
  return (
    <Sheet title="Worksheet from a chapter" sub="Written from your uploaded textbook" onClose={onClose}>
      {books.length === 0 && <p className="mb-4 rounded-xl bg-check-bg px-3 py-2 text-sm text-check">Add the textbook above first, so I can write from the chapter itself.</p>}
      <form onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <Field label="Subject">
            <select className={inputCls} value={subject} onChange={(e) => setSubject(e.target.value)}>
              {(subjects.length ? subjects : SUBJECTS).map((s) => <option key={s}>{s}</option>)}
            </select>
          </Field>
          <Field label="Questions" hint="Leave empty for 10. Up to 30."><input className={inputCls} type="number" min={1} max={30} value={count} onChange={(e) => setCount(e.target.value)} placeholder="10" /></Field>
        </div>
        <Field label="Chapter" hint="A number (2) or the chapter's name (Acids and bases)."><input className={inputCls} value={chapter} onChange={(e) => setChapter(e.target.value)} placeholder="e.g. 2 or Chemical reactions" required maxLength={120} /></Field>
        {family.children.length > 1 && (
          <Field label="For">
            <select className={inputCls} value={childId} onChange={(e) => setChildId(e.target.value)}>
              <option value="">Any child</option>
              {family.children.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </Field>
        )}
        <p className="text-sm text-muted">The mix is objective, written, reasoning and application questions, each tagged with its Bloom&apos;s level.</p>
        <Button className="w-full" size="lg" disabled={busy || !chapter.trim()}>{busy ? "Starting…" : "Make the worksheet"}</Button>
      </form>
    </Sheet>
  );
}

function FromModel({ family, notify, onClose, onDone }: { family: Family; notify: Notify; onClose: () => void; onDone: () => void }) {
  const only = family.children.length === 1 ? family.children[0] : null;
  const [files, setFiles] = useState<File[]>([]);
  const [subject, setSubject] = useState("Science");
  const [grade, setGrade] = useState(only?.grade ?? "");
  const [count, setCount] = useState("");
  const [childId, setChildId] = useState(only?.id ?? "");
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!files.length) return;
    setBusy(true);
    try {
      await makeWorksheetFromModel({ files, subject, grade, count: count ? Number(count) : undefined, childId });
      notify("Got your sample. Writing a similar paper now.");
      onDone();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't read that file.", "wrong");
      setBusy(false);
    }
  }
  return (
    <Sheet title="Paper like your sample" sub="Same style, new questions" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Sample worksheet or question paper" hint="A photo (JPG or PNG), a PDF or a Word .docx file. Up to 6 files, 15 MB each.">
          <input className={inputCls + " py-2"} type="file" multiple accept="image/jpeg,image/png,application/pdf,.pdf,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={(e) => setFiles(Array.from(e.target.files ?? []))} required />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Subject">
            <select className={inputCls} value={subject} onChange={(e) => setSubject(e.target.value)}>{SUBJECTS.map((s) => <option key={s}>{s}</option>)}</select>
          </Field>
          <Field label="Grade"><input className={inputCls} value={grade} onChange={(e) => setGrade(e.target.value)} placeholder="e.g. 6" maxLength={20} /></Field>
        </div>
        <Field label="Questions" hint="Leave empty to match your sample."><input className={inputCls} type="number" min={1} max={30} value={count} onChange={(e) => setCount(e.target.value)} placeholder="Same as the sample" /></Field>
        {family.children.length > 1 && (
          <Field label="For">
            <select className={inputCls} value={childId} onChange={(e) => setChildId(e.target.value)}>
              <option value="">Any child</option>
              {family.children.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </Field>
        )}
        <Button className="w-full" size="lg" disabled={busy || !files.length}>{busy ? "Reading your sample…" : "Make a similar paper"}</Button>
      </form>
    </Sheet>
  );
}

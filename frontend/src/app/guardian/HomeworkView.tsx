"use client";
import { useState } from "react";
import { addConcept, addJeePilot, importHomework, readHomeworkPhoto, type Child, type GuardianHomework, type PageScan } from "@/lib/api";
import { shrinkImageFile } from "@/lib/notebook";
import { Badge, Button, Empty, Field, Icon, PageHeader, Progressbar, SectionTitle, Segmented, dueInfo, inputCls } from "./ui";
import type { Family, Notify } from "./shared";

const SAMPLE = `Maths homework - page 12. Due tomorrow.
1. What is 12 + 15? Show your working.
2. Add 1/2 and 1/3. Show every step.
3. A rectangle is 6 cm by 4 cm. Find its area and its perimeter.
4. Solve for x: 3x + 4 = 19.`;

// A stand-in "photo of a worksheet" for trying the flow without a real photo.
function samplePhoto(): Promise<File> {
  const c = document.createElement("canvas");
  c.width = 640; c.height = 480;
  const g = c.getContext("2d")!;
  g.fillStyle = "#fbf8f1"; g.fillRect(0, 0, 640, 480);
  g.fillStyle = "#222"; g.font = "28px sans-serif";
  ["Science worksheet", "1. States of matter", "2. Why does ice float?", "3. What happens when water boils?"].forEach((t, i) => g.fillText(t, 40, 70 + i * 60));
  return new Promise((res) => c.toBlob((b) => res(new File([b!], "worksheet.png", { type: "image/png" })), "image/png"));
}

export function HomeworkView({ family, initialCompose, notify, refresh }: { family: Family; initialCompose: "homework" | "concept" | "jee"; notify: Notify; refresh: () => void }) {
  const [compose, setCompose] = useState<"homework" | "concept" | "jee">(initialCompose);
  const [filter, setFilter] = useState("all");
  const [state, setState] = useState<"all" | "active" | "done">("all");

  const rows = family.homework
    .map((h) => (filter === "all" ? h : { ...h, children: h.children.filter((c) => c.child_id === filter) }))
    .filter((h) => h.children.length > 0 || filter === "all");
  const isDone = (h: GuardianHomework) => h.children.length > 0 && h.children.every((c) => c.status === "done");
  const visible = rows.filter((h) => state === "all" || (state === "done" ? isDone(h) : !isDone(h)));

  return (
    <div className="space-y-8">
      <PageHeader title="Homework" sub="Add what the school sent, or teach a new idea. It shows up on the tablet right away." />

      <section className="pro-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-[#fafbfe] px-5 py-3.5">
          <Segmented label="What to add" value={compose} onChange={setCompose}
            options={[{ id: "homework", label: "Forward homework" }, { id: "concept", label: "Teach a concept" }, { id: "jee", label: "JEE pilot" }]} />
        </div>
        <div className="p-5">
          {compose === "homework" ? <AddHomework kids={family.children} notify={notify} onAdded={refresh} />
            : compose === "concept" ? <AddConcept kids={family.children} notify={notify} onAdded={refresh} />
            : <AddJeePilot kids={family.children} notify={notify} onAdded={refresh} />}
        </div>
      </section>

      <section>
        <SectionTitle title="All homework" sub={`${family.homework.length} in total`} />
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <Segmented label="Show" value={state} onChange={setState}
            options={[{ id: "all", label: "All" }, { id: "active", label: "To do" }, { id: "done", label: "Done" }]} />
          {family.children.length > 1 && (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Show homework for">
              {[{ id: "all", name: "Everyone" }, ...family.children].map((c) => (
                <button key={c.id} onClick={() => setFilter(c.id)} aria-pressed={filter === c.id}
                  className={`h-9 rounded-full px-4 text-sm font-semibold ring-1 transition ${filter === c.id ? "bg-ink text-white ring-ink" : "bg-white text-muted ring-line hover:text-ink"}`}>{c.name}</button>
              ))}
            </div>
          )}
        </div>
        {!family.loaded ? null : visible.length === 0 ? (
          <Empty icon="book" title={family.homework.length === 0 ? "No homework yet" : "Nothing here"} body={family.homework.length === 0 ? "Forward a photo, PDF or WhatsApp message above and Drishti sets it up." : "Try a different filter."} />
        ) : (
          <ul className="space-y-3">
            {visible.map((h) => {
              const due = dueInfo(h.due_on);
              return (
                <li key={h.homework_id} className="pro-card pro-in p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="mb-1 flex flex-wrap items-center gap-2">
                        {h.kind === "concept" && <Badge tone="brand">Concept</Badge>}
                        {h.subject && <span className="text-xs font-semibold tracking-wide text-muted uppercase">{h.subject}</span>}
                      </div>
                      <p className="text-[17px] font-semibold tracking-tight">{h.title}</p>
                    </div>
                    {due && <Badge tone={due.tone} dot>{due.label}</Badge>}
                  </div>
                  <ul className="mt-4 grid gap-3 sm:grid-cols-2">
                    {h.children.map((c) => (
                      <li key={c.child_id} className="rounded-xl bg-paper p-3">
                        <div className="mb-2 flex items-center justify-between text-sm">
                          <span className="font-semibold">{c.name}</span>
                          <span className={c.status === "done" ? "font-semibold text-good" : "text-muted"}>
                            {c.status === "new" ? "Not started" : c.status === "done" ? "Done" : `${c.solved} of ${h.total}`}
                          </span>
                        </div>
                        <Progressbar value={c.status === "done" ? 100 : h.total ? (c.solved / h.total) * 100 : 0} tone={c.status === "done" ? "good" : "brand"} />
                      </li>
                    ))}
                  </ul>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}

function AddHomework({ kids, notify, onAdded }: { kids: Child[]; notify: Notify; onAdded: () => void }) {
  const [childId, setChildId] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [more, setMore] = useState(false);
  const [title, setTitle] = useState("");
  const [subject, setSubject] = useState("");
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<PageScan | null>(null);
  const [showScan, setShowScan] = useState(false);

  /** A photo is read first and its words put in the box, so they can be checked and fixed before anything is added. */
  async function pick(f: File | null) {
    setFile(null); setScan(null); setShowScan(false);
    if (!f) return;
    if (!f.type.startsWith("image/")) { setFile(f); return; }
    setBusy(true);
    try {
      const compact = await shrinkImageFile(f);
      const r = await readHomeworkPhoto(compact);
      setText((t) => (t.trim() ? `${t.trim()}\n${r.text}` : r.text));
      setScan(r.scan);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't read that photo.", "wrong");
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    if (!text.trim() && !file) return;
    setBusy(true);
    try {
      const f = new FormData();
      if (title.trim()) f.set("title", title.trim());
      if (subject.trim()) f.set("subject", subject.trim());
      if (childId) f.set("child_id", childId);
      if (text.trim()) f.set("text", text);
      if (file) f.set("file", await shrinkImageFile(file));
      const r = await importHomework(f);
      notify(`Added “${r.title}” (${r.subject}) with ${r.questions} question${r.questions === 1 ? "" : "s"}${r.due_on ? `, due ${r.due_on}` : ""}. It's on the tablet now.`);
      setTitle(""); setSubject(""); setText(""); setFile(null); setScan(null); setShowScan(false);
      onAdded();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't add that homework.", "wrong");
    } finally {
      setBusy(false);
    }
  }

  const unclear = scan?.lines.some((l) => l.unclear);
  return (
    <form onSubmit={(e) => { e.preventDefault(); void send(); }} className="space-y-4">
      <div className="grid gap-4 md:grid-cols-[minmax(0,15rem)_1fr]">
        <label className="group flex min-h-40 cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-[#cfd3e4] bg-[#fafbfe] p-5 text-center transition hover:border-blue hover:bg-[#f3f2fe]">
          <span className="grid size-11 place-items-center rounded-2xl bg-[#eceafd] text-blue transition group-hover:scale-105"><Icon name="camera" className="size-6" /></span>
          <span className="text-[15px] font-semibold">{file ? file.name : busy && !text ? "Reading…" : "Photo or PDF"}</span>
          <span className="text-xs text-muted">Tap to choose a worksheet. Drishti reads it on this device first.</span>
          <input type="file" accept="image/jpeg,image/png,.pdf,.txt,application/pdf,text/plain" className="sr-only" onChange={(e) => { void pick(e.target.files?.[0] ?? null); e.target.value = ""; }} />
        </label>
        <div className="space-y-2">
          <Field label="Or paste the message" hint="A forwarded WhatsApp message, or just a line like “Maths: chapter 5 fractions” or “Science: exercise 3 A, questions 1 to 5”. With the textbook uploaded under Books, Drishti finds the chapter and takes the questions from it.">
            <textarea value={text} onChange={(e) => setText(e.target.value)} rows={scan ? 9 : 6} placeholder="Maths homework, page 12. Due tomorrow…" className={`${inputCls} h-auto py-3 leading-relaxed`} />
          </Field>
        </div>
      </div>

      {scan && (
        <div className="rounded-2xl bg-[#f3f2fe] p-4 text-sm">
          <div className="flex flex-wrap items-center gap-3">
            <Icon name="eye" className="size-5 text-blue" />
            <p className="flex-1 font-medium text-ink">Photo read. The words are in the box above, so check them and fix anything wrong.</p>
            <button type="button" onClick={() => setShowScan(!showScan)} className="font-semibold text-blue hover:underline">{showScan ? "Hide details" : "Check what was read"}</button>
          </div>
          {unclear && <p className="mt-2 font-semibold text-check">Some lines were hard to make out. Please check them.</p>}
          {showScan && (
            <ul className="mt-3 divide-y divide-line overflow-hidden rounded-xl bg-white ring-1 ring-line">
              {scan.lines.map((l, i) => (
                <li key={i} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-3 py-2">
                  <span className="font-mono text-[13px] text-ink">{l.text}</span>
                  <span className={`text-xs ${l.unclear || l.conf < 0.6 ? "font-semibold text-check" : "text-muted"}`}>
                    {l.source === "ai" ? "read by AI" : "read on this device"} · {Math.round(l.conf * 100)}% sure{l.unclear ? " · hard to make out" : ""}{l.offline_text ? ` · device first saw “${l.offline_text}”` : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {more && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Title (optional)"><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Worked out for you if left empty" className={inputCls} /></Field>
          <Field label="Subject (optional)"><input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="Maths, Science…" className={inputCls} /></Field>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-5 gap-y-3 border-t border-line pt-4">
        <button type="button" onClick={() => setMore(!more)} className="text-sm font-semibold text-muted hover:text-ink">{more ? "Fewer options" : "Title and subject"}</button>
        <button type="button" disabled={busy} onClick={async () => void pick(await samplePhoto())} className="text-sm font-semibold text-muted hover:text-ink">Try a sample photo</button>
        <button type="button" onClick={() => setText(SAMPLE)} className="text-sm font-semibold text-muted hover:text-ink">Sample message</button>
        <div className="ml-auto flex items-center gap-3">
          <select value={childId} onChange={(e) => setChildId(e.target.value)} aria-label="For" className={`${inputCls} w-auto pr-8`}>
            <option value="">For everyone</option>
            {kids.map((c) => <option key={c.id} value={c.id}>For {c.name}</option>)}
          </select>
          <Button disabled={busy || (!text.trim() && !file)} icon="plus">{busy ? "Working…" : "Add homework"}</Button>
        </div>
      </div>
    </form>
  );
}

function AddConcept({ kids, notify, onAdded }: { kids: Child[]; notify: Notify; onAdded: () => void }) {
  const [topic, setTopic] = useState("");
  const [subject, setSubject] = useState("");
  const [childId, setChildId] = useState("");
  const [busy, setBusy] = useState(false);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (!topic.trim() || !subject.trim()) return;
    setBusy(true);
    try {
      const r = await addConcept({ topic: topic.trim(), subject: subject.trim(), child_id: childId || undefined });
      notify(`Ready: “${r.title}”. A short lesson, then ${r.questions} practice question${r.questions === 1 ? "" : "s"}.`);
      setTopic(""); setSubject("");
      onAdded();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't make that lesson.", "wrong");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={send} className="space-y-4">
      <div className="flex items-start gap-3 rounded-2xl bg-[#f3f2fe] p-4 text-sm">
        <Icon name="spark" className="mt-0.5 size-5 shrink-0 text-blue" />
        <p>Name something to learn. Drishti writes a short lesson at your child&apos;s grade, then practice questions it checks like homework.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-[1fr_12rem]">
        <Field label="Concept"><input value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="e.g. Adding fractions" maxLength={200} className={inputCls} /></Field>
        <Field label="Subject"><input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="e.g. Maths" maxLength={100} className={inputCls} /></Field>
      </div>
      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-4">
        <select value={childId} onChange={(e) => setChildId(e.target.value)} aria-label="For" className={`${inputCls} w-auto pr-8`}>
          <option value="">For everyone</option>
          {kids.map((c) => <option key={c.id} value={c.id}>For {c.name}</option>)}
        </select>
        <Button disabled={busy || !topic.trim() || !subject.trim()} icon="spark">{busy ? "Writing the lesson…" : "Create lesson"}</Button>
      </div>
    </form>
  );
}

const PILOT_SUBJECTS = [["maths", "Maths"], ["physics", "Physics"], ["chemistry", "Chemistry"]] as const;

/** Adds the 30-question JEE pilot set (ten each of Maths, Physics and Chemistry) so a student can try exam-level questions on the tablet or a phone stand. */
function AddJeePilot({ kids, notify, onAdded }: { kids: Child[]; notify: Notify; onAdded: () => void }) {
  const [kid, setKid] = useState(kids[0]?.id ?? "");
  const [subjects, setSubjects] = useState<string[]>(["maths", "physics", "chemistry"]);
  const [busy, setBusy] = useState(false);
  const toggle = (id: string) => setSubjects((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  async function add() {
    setBusy(true);
    try {
      const r = await addJeePilot(kid, subjects);
      notify(`Added ${r.added.map((a) => a.title.replace("JEE pilot: ", "")).join(", ")}. It's on the tablet now.`);
      onAdded();
    } catch (e) { notify(e instanceof Error ? e.message : "That didn't work.", "wrong"); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">Ten original JEE-Main-style questions for each subject, with worked solutions. It is a small pilot to see how well Drishti reads handwritten working and marks it at this level, not a full question bank.</p>
      {kids.length > 1 && (
        <label className="block"><span className="mb-1 block text-sm font-semibold">For</span>
          <select value={kid} onChange={(e) => setKid(e.target.value)} className={inputCls}>{kids.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      )}
      <div className="flex flex-wrap gap-2" role="group" aria-label="Subjects">
        {PILOT_SUBJECTS.map(([id, label]) => (
          <button type="button" key={id} aria-pressed={subjects.includes(id)} onClick={() => toggle(id)}
            className={`h-10 rounded-full px-4 text-sm font-semibold ring-1 ${subjects.includes(id) ? "bg-ink text-white ring-ink" : "bg-white text-muted ring-line"}`}>{label} · 10</button>
        ))}
      </div>
      <Button onClick={add} disabled={busy || !kid || subjects.length === 0} icon="plus">{busy ? "Adding…" : `Add ${subjects.length * 10} questions`}</Button>
    </div>
  );
}

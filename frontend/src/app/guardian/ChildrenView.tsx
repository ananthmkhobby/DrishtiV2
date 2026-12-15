"use client";
import { useEffect, useState } from "react";
import { addChild, learningRecord, updateChild, type LearningRecord, type Child, type ChildProgress, type CoachCard, type Independence } from "@/lib/api";
import { Avatar, AVATARS } from "@/components/Avatar";
import { Badge, Button, Empty, Field, Icon, PageHeader, Progressbar, Sheet, SectionTitle, Skeleton, inputCls } from "./ui";
import { FriendsSheet } from "./FriendsSheet";
import { StreetSheet } from "./StreetSheet";
import { loadChild, type Family, type Notify } from "./shared";

const REWARD_MINUTES = [0, 15, 20, 30, 45, 60];

export function ChildrenView({ family, notify, refresh, openProgress }: { family: Family; notify: Notify; refresh: () => void; openProgress: (id: string) => void }) {
  const [rules, setRules] = useState<Child | null>(null);
  const [friends, setFriends] = useState<Child | null>(null);
  const [street, setStreet] = useState<Child | null>(null);
  const [adding, setAdding] = useState(false);
  return (
    <div className="space-y-6">
      <PageHeader title="Children" sub="Profiles, rewards and how much help each child gets."
        action={<Button icon="plus" onClick={() => setAdding(true)}>Add child</Button>} />
      {!family.loaded ? <div className="grid gap-4 sm:grid-cols-2"><Skeleton className="h-52" /><Skeleton className="h-52" /></div>
        : family.children.length === 0 ? (
          <Empty icon="users" title="Add your first child" body="Each child gets their own profile, buddy and progress." action={<Button icon="plus" onClick={() => setAdding(true)}>Add child</Button>} />
        ) : (
          <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {family.children.map((c) => {
              const indAll = family.indep[c.id];
              const ind = indAll?.this_week;
              const early = !!ind && ind.total > 0 && !indAll?.enough_evidence;
              return (
                <li key={c.id} className="pro-card pro-in flex flex-col gap-4 p-5">
                  <div className="flex items-center gap-4">
                    <Avatar name={c.avatar} size="md" />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-lg font-semibold tracking-tight">{c.name}</p>
                      <p className="text-sm text-muted">{c.grade ? `Grade ${c.grade}` : "Grade not set"}</p>
                    </div>
                    {c.has_pin && <Badge tone="neutral"><Icon name="lock" className="size-3.5" />PIN</Badge>}
                  </div>
                  <div className="rounded-xl bg-paper p-3.5">
                    <div className="mb-2 flex items-baseline justify-between text-sm">
                      <span className="text-muted">Thinking on their own, this week</span>
                      <span className="font-semibold">{ind && ind.total > 0 ? `${ind.independent_pct}%` : "–"}{ind && ind.total > 0 && <span className="ml-1 text-xs font-normal text-muted">of {ind.total}{early ? " · early days" : ""}</span>}</span>
                    </div>
                    <Progressbar value={ind?.independent_pct ?? 0} tone={early ? "brand" : "good"} />
                  </div>
                  <dl className="grid grid-cols-2 gap-3 text-sm">
                    <div><dt className="text-muted">Reward</dt><dd className="font-semibold">{c.reward_minutes ? `${c.reward_minutes} min${c.reward_label ? ` · ${c.reward_label}` : ""}` : "None"}</dd></div>
                    <div><dt className="text-muted">Show the answer</dt><dd className="font-semibold">{c.answer_after_tries ? `After ${c.answer_after_tries} tries` : "Never"}</dd></div>
                  </dl>
                  <div className="mt-auto grid grid-cols-2 gap-2">
                    <Button variant="soft" className="w-full" icon="eye" onClick={() => openProgress(c.id)}>Progress</Button>
                    <Button variant="soft" className="w-full" onClick={() => setRules(c)}>Rules</Button>
                    <Button variant="soft" className="w-full" onClick={() => setStreet(c)}>Street</Button>
                    <Button variant="soft" className="w-full" onClick={() => setFriends(c)}>Friends</Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      {street && <StreetSheet kid={street} notify={notify} onClose={() => setStreet(null)} onSaved={refresh} />}
      {friends && <FriendsSheet kid={friends} notify={notify} onClose={() => setFriends(null)} />}
      {rules && <RulesSheet kid={rules} notify={notify} onClose={() => setRules(null)} onSaved={refresh} />}
      {adding && <AddChildSheet notify={notify} onClose={() => setAdding(false)} onSaved={refresh} />}
    </div>
  );
}

function RulesSheet({ kid, notify, onClose, onSaved }: { kid: Child; notify: Notify; onClose: () => void; onSaved: () => void }) {
  const [minutes, setMinutes] = useState(kid.reward_minutes ?? 0);
  const [label, setLabel] = useState(kid.reward_label ?? "");
  const [after, setAfter] = useState(kid.answer_after_tries ?? 0);
  const [busy, setBusy] = useState(false);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await updateChild(kid.id, { reward_minutes: minutes, reward_label: label, answer_after_tries: after });
      notify(`Saved ${kid.name}'s rules.`);
      onSaved(); onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't save.", "wrong");
      setBusy(false);
    }
  }
  return (
    <Sheet title={`${kid.name}'s rules`} sub="Rewards and how answers are shown" onClose={onClose}>
      <form onSubmit={save} className="space-y-5">
        <div className="pro-card space-y-4 p-5">
          <h3 className="font-semibold">Reward</h3>
          <p className="text-sm text-muted">Unlocks once, after the homework due by tomorrow is done.</p>
          <div className="grid gap-3 sm:grid-cols-[9rem_1fr]">
            <Field label="Time">
              <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className={inputCls}>
                {REWARD_MINUTES.map((m) => <option key={m} value={m}>{m === 0 ? "No reward" : `${m} min`}</option>)}
              </select>
            </Field>
            <Field label="Of what"><input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Drawing app" className={inputCls} /></Field>
          </div>
        </div>
        <div className="pro-card space-y-4 p-5">
          <h3 className="font-semibold">Showing answers</h3>
          <p className="text-sm text-muted">The answer stays hidden until your child has really tried.</p>
          <Field label="Show the answer">
            <select value={after} onChange={(e) => setAfter(Number(e.target.value))} className={inputCls}>
              {[0, 2, 3, 5].map((n) => <option key={n} value={n}>{n === 0 ? "Never" : `After ${n} tries`}</option>)}
            </select>
          </Field>
        </div>
        <Button size="lg" className="w-full" disabled={busy}>{busy ? "Saving…" : "Save rules"}</Button>
      </form>
    </Sheet>
  );
}

function AddChildSheet({ notify, onClose, onSaved }: { notify: Notify; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState("");
  const [grade, setGrade] = useState("");
  const [avatar, setAvatar] = useState(AVATARS[0]);
  const [pin, setPin] = useState("");
  const [busy, setBusy] = useState(false);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      await addChild({ name: name.trim(), grade: grade.trim() || undefined, avatar, pin: /^\d{4,6}$/.test(pin) ? pin : undefined });
      notify(`${name.trim()} is added. They can pick their picture on the tablet.`);
      onSaved(); onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Couldn't add the child.", "wrong");
      setBusy(false);
    }
  }
  return (
    <Sheet title="Add a child" sub="A profile with their own buddy and progress" onClose={onClose}>
      <form onSubmit={save} className="space-y-5">
        <div className="flex justify-center py-2"><Avatar name={avatar} size="lg" /></div>
        <div className="flex flex-wrap justify-center gap-2" role="radiogroup" aria-label="Picture">
          {AVATARS.map((a) => (
            <button key={a} type="button" role="radio" aria-checked={avatar === a} aria-label={a} onClick={() => setAvatar(a)}
              className={`rounded-full p-1 transition ${avatar === a ? "ring-2 ring-blue ring-offset-2" : "opacity-70 hover:opacity-100"}`}><Avatar name={a} size="sm" /></button>
          ))}
        </div>
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} placeholder="First name" className={inputCls} autoFocus /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Grade"><input value={grade} onChange={(e) => setGrade(e.target.value)} placeholder="e.g. 4" className={inputCls} /></Field>
          <Field label="PIN (optional)" hint="4 to 6 digits"><input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 6))} inputMode="numeric" placeholder="••••" className={inputCls} /></Field>
        </div>
        <Button size="lg" className="w-full" disabled={busy || !name.trim()}>{busy ? "Adding…" : "Add child"}</Button>
      </form>
    </Sheet>
  );
}

// ── Progress ────────────────────────────────────────────────────────────────

const PATH_STYLE = [
  { key: "alone", label: "On their own", bar: "bg-good" },
  { key: "self_fixed", label: "Fixed it themselves", bar: "bg-blue" },
  { key: "after_hint", label: "After a hint", bar: "bg-check" },
  { key: "answer_shown", label: "Answer was shown", bar: "bg-wrong" },
] as const;

export function IndependenceBlock({ data }: { data: Independence }) {
  const t = data.this_week;
  if (t.total === 0) return <p className="rounded-xl bg-paper p-4 text-sm text-muted">Nothing finished this week yet.</p>;
  const last = data.last_week.independent_pct;
  const delta = last === null ? null : (t.independent_pct ?? 0) - last;
  const firm = data.enough_evidence;
  const weeks = data.trend.filter((w) => w.total > 0);
  return (
    <div className="space-y-4">
      <p className="text-[15px] leading-relaxed">{data.summary}</p>
      <div className="flex items-end justify-between gap-4">
        <p className={`text-5xl font-semibold tracking-tight ${firm ? "" : "text-muted"}`}>{t.independent_pct}<span className="text-2xl text-muted">%</span></p>
        {firm && delta !== null && (
          <Badge tone={delta > 0 ? "good" : delta < 0 ? "wrong" : "neutral"}>{delta > 0 ? `▲ ${delta} pts vs last week` : delta < 0 ? `▼ ${-delta} pts vs last week` : "Same as last week"}</Badge>
        )}
        {!firm && <Badge tone="neutral">Early days · {t.total} of {data.min_evidence}</Badge>}
      </div>
      <p className="-mt-2 text-sm text-muted">got it on their own (first try or after fixing it themselves), this week</p>
      <div className="flex h-3 overflow-hidden rounded-full bg-[#eceef5]" role="img" aria-label="How the questions were finished">
        {PATH_STYLE.map((p) => t[p.key] > 0 && <div key={p.key} className={p.bar} style={{ width: `${(t[p.key] / t.total) * 100}%` }} />)}
      </div>
      <ul className="grid grid-cols-2 gap-2 text-sm">
        {PATH_STYLE.map((p) => (
          <li key={p.key} className="flex items-center gap-2"><span className={`size-2.5 rounded-full ${p.bar}`} /><span className="text-muted">{p.label}</span><b className="ml-auto">{t[p.key]}</b></li>
        ))}
      </ul>
      {weeks.length > 1 && (
        <div>
          <p className="mb-1.5 text-sm font-semibold">The last four weeks</p>
          <ul className="space-y-1 text-sm">
            {data.trend.map((w) => (
              <li key={w.week_start} className="flex items-center gap-3">
                <span className="w-16 text-muted">{new Date(w.week_start).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</span>
                {w.total > 0 ? (
                  <>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-[#eceef5]"><div className="h-full bg-good" style={{ width: `${w.independent_pct ?? 0}%` }} /></div>
                    <span className="w-28 text-right text-muted">{w.independent_pct}% of {w.total} · {w.help_per_question} help/q</span>
                  </>
                ) : <span className="text-muted">no questions</span>}
              </li>
            ))}
          </ul>
          <p className="mt-1 text-xs text-muted">Fewer help rounds per question over the weeks is the goal.</p>
        </div>
      )}
      {data.revision.length > 0 && (
        <div className="rounded-xl bg-wrong-bg p-3.5 text-sm">
          <p className="mb-1 font-semibold">Marked for revision (the answer was shown)</p>
          <ul className="list-disc space-y-0.5 pl-5">
            {data.revision.map((r, i) => <li key={i}>{r.subject ? `${r.subject}: ` : ""}{r.question}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

export function CoachBlock({ card }: { card: CoachCard }) {
  return (
    <div className="space-y-2 rounded-2xl bg-check-bg p-4 text-[15px] text-ink">
      <p className="font-semibold">{card.title}{card.times && card.times > 1 ? <span className="font-normal text-muted"> · came up {card.times} times</span> : null}</p>
      <p>{card.ask}</p>
      <p><b>Try at home:</b> {card.try_at_home}</p>
    </div>
  );
}

const BAND: Record<string, { label: string; tone: "good" | "brand" | "check" | "neutral" }> = {
  secure: { label: "Secure", tone: "good" }, building: { label: "Building", tone: "brand" }, "needs practice": { label: "Needs practice", tone: "check" }, new: { label: "Just started", tone: "neutral" },
};

/** Every topic the child has worked on, kept over the months: how secure it is and what is due for a second look. */
function TopicsSoFar({ childId }: { childId: string }) {
  const [rec, setRec] = useState<LearningRecord | null>(null);
  useEffect(() => { learningRecord(childId).then(setRec).catch(() => setRec(null)); }, [childId]);
  if (!rec || rec.topics.length === 0) return null;
  return (
    <section className="space-y-3">
      <SectionTitle title="Topics so far" />
      <p className="text-sm text-muted">{rec.totals.finished} questions finished across {rec.totals.topics} topic{rec.totals.topics === 1 ? "" : "s"}. {rec.totals.secure} secure{rec.totals.review_due ? `, ${rec.totals.review_due} due for a second look` : ""}.</p>
      <ul className="pro-card divide-y divide-line">
        {rec.topics.map((t) => (
          <li key={t.subject + t.topic} className="flex items-start gap-3 p-4 text-sm">
            <span className="min-w-0 flex-1">
              <span className="block font-semibold capitalize">{t.topic} <span className="font-normal text-muted">· {t.subject}</span></span>
              <span className="block text-muted">
                {t.finished} done: {t.alone} on their own{t.after_help ? `, ${t.after_help} with help` : ""}{t.needed_revision ? `, ${t.needed_revision} to revise` : ""}
                {t.review_due ? " · due for a second look" : ""}
              </span>
            </span>
            <Badge tone={BAND[t.band].tone}>{BAND[t.band].label}</Badge>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ProgressSheet({ data, onClose }: { data: ChildProgress | null; onClose: () => void }) {
  return (
    <Sheet title={data ? `How is ${data.child.name} doing?` : "Loading…"} sub={data?.child.grade ? `Grade ${data.child.grade}` : undefined} onClose={onClose}>
      {!data ? <Skeleton className="h-48" /> : (
        <>
          {data.independence && <section className="pro-card p-5"><IndependenceBlock data={data.independence} /></section>}
          {data.independence && data.independence.coach.length > 0 && (
            <section className="space-y-3">
              <SectionTitle title="Worth practising together" />
              {data.independence.coach.map((c) => <CoachBlock key={c.code} card={c} />)}
            </section>
          )}
          <TopicsSoFar childId={data.child.id} />
          <section className="space-y-3">
            <SectionTitle title="Homework" />
            {data.homework.length === 0 && <p className="text-sm text-muted">No homework yet.</p>}
            {data.homework.map((h) => (
              <div key={h.homework_id} className="pro-card p-5">
                <div className="mb-3 flex items-start justify-between gap-3">
                  <p className="font-semibold">{h.kind === "concept" && <span className="mr-2"><Badge tone="brand">Concept</Badge></span>}{h.title}</p>
                  <span className="shrink-0 text-sm text-muted">{h.solved}/{h.total}</span>
                </div>
                <Progressbar value={h.total ? (h.solved / h.total) * 100 : 0} tone={h.solved === h.total && h.total > 0 ? "good" : "brand"} />
                <ol className="mt-4 space-y-3">
                  {h.questions.map((q) => (
                    <li key={q.question_id} className="flex gap-3 text-sm">
                      <span className={`mt-0.5 grid size-6 shrink-0 place-items-center rounded-full text-xs font-bold ${q.solved ? "bg-good-bg text-good" : q.attempts ? "bg-check-bg text-check" : "bg-paper text-muted"}`}>
                        {q.solved ? <Icon name="check" className="size-3.5" /> : q.attempts ? "!" : "·"}
                      </span>
                      <span className="min-w-0">
                        {q.text}
                        {q.attempts > 0 && <span className="text-muted"> · {q.attempts} {q.attempts === 1 ? "try" : "tries"}</span>}
                        {q.last_state === "revealed" && <span className="font-semibold text-wrong"> · answer was shown</span>}
                        {q.struggled_with.length > 0 && <span className="mt-0.5 block text-check">Struggled with: {q.struggled_with.join("; ")}</span>}
                      </span>
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </section>
        </>
      )}
    </Sheet>
  );
}

export { loadChild };

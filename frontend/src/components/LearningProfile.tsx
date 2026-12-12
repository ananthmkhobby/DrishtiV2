"use client";
import { useCallback, useEffect, useState } from "react";
import { ApiError, eraseChildData, exportChild, getGrowth, purgePhotos, setConsent, type Child, type Growth } from "@/lib/api";

const STRAND_NAME: Record<string, string> = { reading: "Reading", writing: "Writing", maths: "Maths", communication: "Speaking and explaining" };
const MOOD_EMOJI: Record<string, string> = { happy: "😊", excited: "🤩", calm: "😌", tired: "😴", worried: "😟", sad: "😢", angry: "😠" };

/** One place for a parent to see how a child is growing, and to stay in control of what is kept. */
export function LearningProfiles({ kids }: { kids: Child[] }) {
  const [id, setId] = useState<string>(kids[0]?.id ?? "");
  const child = kids.find((k) => k.id === id) ?? kids[0];
  if (!child) return <p className="text-muted">Add a child first.</p>;
  return (
    <div className="space-y-4">
      {kids.length > 1 && (
        <div className="flex flex-wrap gap-2" role="group" aria-label="Choose a child">
          {kids.map((k) => (
            <button key={k.id} onClick={() => setId(k.id)} aria-pressed={child.id === k.id}
              className={`h-11 rounded-full px-5 font-semibold ring-1 ring-line ${child.id === k.id ? "bg-ink text-white" : "bg-card"}`}>{k.name}</button>
          ))}
        </div>
      )}
      <ChildProfile key={child.id} child={child} />
    </div>
  );
}

function ChildProfile({ child }: { child: Child }) {
  const [g, setG] = useState<Growth | null>(null);
  const [agree, setAgree] = useState(false);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => getGrowth(child.id).then(setG).catch((e) => setMsg(e instanceof ApiError ? e.message : "Couldn't load.")), [child.id]);
  useEffect(() => { void load(); }, [load]);

  const act = async (fn: () => Promise<string | void>) => {
    setBusy(true);
    setMsg("");
    try { const m = await fn(); if (m) setMsg(m); await load(); } catch (e) { setMsg(e instanceof ApiError ? e.message : "Something went wrong."); } finally { setBusy(false); }
  };

  const download = () => act(async () => {
    const data = await exportChild(child.id);
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${child.name.toLowerCase()}-drishti-data.json`;
    a.click();
    URL.revokeObjectURL(url);
    return "Downloaded everything we hold about " + child.name + ".";
  });

  const erase = () => {
    if (!window.confirm(`Delete everything Drishti has learned about ${child.name}: skills, daily plans, feelings, homework attempts, photos and study chats? Their profile stays. This cannot be undone.`)) return;
    void act(async () => {
      const c = await eraseChildData(child.id);
      return `Deleted ${c.skills} skills, ${c.plans} daily plans, ${c.attempts} homework attempts, ${c.photos} photos and ${c.messages} study messages.`;
    });
  };

  if (!g) return <p className="text-muted">{msg || "Loading…"}</p>;
  const consented = !!g.consent.at;
  const notes = g.flags;

  return (
    <div className="space-y-5">
      {msg && <p role="status" className="rounded-xl bg-good-bg p-3 text-good">{msg}</p>}

      {!consented ? (
        <section className="space-y-3 rounded-2xl bg-card p-4 ring-1 ring-line">
          <h3 className="text-lg font-semibold">Turn on Today&apos;s adventure for {child.name}</h3>
          <p>A short daily plan (about 15 minutes) of reading, maths, writing or speaking, exploring the world, and something fun or kind. It adapts to what {child.name} can already do and moves on only when a skill is secure.</p>
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
            <li><b>What we keep:</b> which skills were practised and how it went, how {child.name} said they felt, what they wrote or said in open questions and in chats with the pretend friends on Neighbourhood Lane (so you can read it), and homework photos for 30 days.</li>
            <li><b>What goes to an AI service (OpenAI):</b> the activity text, and what {child.name} writes or says. Never their name. Anything shown to a child is checked for safety first.</li>
            <li><b>Neighbourhood Lane:</b> {child.name} can chat with made-up friends who are played by AI, clearly labelled, never real children. Phone numbers, emails and meeting-up talk are blocked from going to the AI, and you can read every chat below.</li>
            <li><b>What we do not do:</b> no ads, no selling data, no tracking across other sites.</li>
            <li><b>If {child.name} writes something worrying</b> (feeling unsafe, left out, very sad), the app replies with a short fixed kind message, tells them to talk to a grown-up, and leaves you a note below. It is a safety net, not counselling, and it will miss things.</li>
            <li>You can download or delete everything at any time, and withdraw this consent.</li>
          </ul>
          <label className="flex items-start gap-3">
            <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} className="mt-1.5 h-5 w-5" />
            <span>I am {child.name}&apos;s parent or legal guardian, and I agree to the above.</span>
          </label>
          <button disabled={!agree || busy} onClick={() => void act(async () => { await setConsent(child.id, true); return "Today's adventure is on for " + child.name + "."; })}
            className="h-12 rounded-xl bg-ink px-6 font-semibold text-white disabled:opacity-40">Turn it on</button>
        </section>
      ) : (
        <>
          {notes.length > 0 && (
            <section className="space-y-2" aria-label="Worth a look">
              <h3 className="font-semibold">Worth a look</h3>
              {notes.map((f, i) => (
                <p key={i} className={`rounded-xl p-3 ${f.level === "high" ? "bg-wrong-bg text-wrong" : "bg-check-bg text-check"}`}>
                  <span className="block text-sm opacity-80">{new Date(f.day + "T00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}</span>
                  {f.text}
                </p>
              ))}
            </section>
          )}

          <div className="flex flex-wrap gap-3 text-lg">
            <span className="rounded-full bg-check-bg px-4 py-1.5 font-semibold text-check">⭐ {g.stars} stars this fortnight</span>
            <span className="rounded-full bg-good-bg px-4 py-1.5 font-semibold text-good">{g.streak} {g.streak === 1 ? "day" : "days"} in a row</span>
          </div>

          <section className="space-y-3">
            <h3 className="font-semibold">Skills</h3>
            {g.strands.map((s) => (
              <div key={s.strand} className="rounded-2xl bg-card p-4 ring-1 ring-line">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="font-semibold">{STRAND_NAME[s.strand] ?? s.strand}</p>
                  {s.working_on && <p className="text-sm text-muted">Working on: {s.working_on}</p>}
                </div>
                <ul className="mt-2 space-y-2">
                  {s.skills.map((k) => (
                    <li key={k.key} className="text-sm">
                      <div className="flex justify-between gap-3">
                        <span>{k.secure ? "✓ " : ""}{k.label}</span>
                        <span className="shrink-0 text-muted">{k.level}{k.seen ? ` · ${k.seen}×` : ""}</span>
                      </div>
                      <div className="mt-1 h-2 overflow-hidden rounded-full bg-paper" role="img" aria-label={`${k.label}: ${Math.round(k.mastery * 100)} percent`}>
                        <div className={`h-full rounded-full ${k.secure ? "bg-good" : "bg-blue"}`} style={{ width: `${Math.round(k.mastery * 100)}%` }} />
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            <p className="text-sm text-muted">A skill counts as secure (✓) only when it is high and has been seen at least three times; then it comes back for spaced reviews.</p>
          </section>

          {g.moods.length > 0 && (
            <section>
              <h3 className="font-semibold">How {child.name} has been feeling</h3>
              <ul className="mt-2 flex flex-wrap gap-2">
                {g.moods.map((m) => (
                  <li key={m.day} title={`${m.day}: ${m.mood}`} className="grid h-12 w-12 place-items-center rounded-full bg-card text-2xl ring-1 ring-line">{MOOD_EMOJI[m.mood] ?? "·"}</li>
                ))}
              </ul>
            </section>
          )}

          {(g.friend_chats?.length ?? 0) > 0 && (
            <section className="space-y-2">
              <h3 className="font-semibold">Chats with pretend friends</h3>
              <p className="text-sm text-muted">The friends are characters played by AI, not real children. Every chat is kept here for you to read.</p>
              {g.friend_chats!.map((c, i) => (
                <details key={i} className="rounded-xl bg-card p-3 ring-1 ring-line">
                  <summary className="cursor-pointer">
                    <span className="font-semibold">{c.friend}</span> · {c.mode === "help" ? "helped them understand" : "asked them"} · {new Date(c.day + "T00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" })}
                    {c.stars > 0 ? ` · ${"⭐".repeat(c.stars)}` : ""}
                  </summary>
                  <ul className="mt-2 space-y-1 text-sm">
                    {c.turns.map((t, j) => <li key={j}><b>{t.role === "child" ? child.name : c.friend}:</b> {t.text}</li>)}
                  </ul>
                </details>
              ))}
            </section>
          )}

          {g.explored.length > 0 && (
            <section>
              <h3 className="font-semibold">Explored recently</h3>
              <p className="text-muted">{g.explored.join(" · ")}</p>
              <p className="text-sm text-muted">These cards are written by AI and fact-checked by a second AI pass. They have not been reviewed by a person.</p>
            </section>
          )}
        </>
      )}

      <section className="space-y-3 rounded-2xl bg-card p-4 ring-1 ring-line">
        <h3 className="font-semibold">Privacy</h3>
        <p className="text-sm text-muted">Homework photos are deleted automatically after 30 days; the text that was read from them is kept. Nothing here is shared with anyone else.</p>
        <div className="flex flex-wrap gap-3">
          <button disabled={busy} onClick={() => void download()} className="h-12 rounded-xl bg-paper px-5 font-semibold ring-1 ring-line disabled:opacity-40">Download everything</button>
          <button disabled={busy} onClick={() => void act(async () => { const r = await purgePhotos(); return `Deleted ${r.deleted} photo${r.deleted === 1 ? "" : "s"} older than ${r.retention_days} days.`; })}
            className="h-12 rounded-xl bg-paper px-5 font-semibold ring-1 ring-line disabled:opacity-40">Delete old photos now</button>
          <button disabled={busy} onClick={erase} className="h-12 rounded-xl bg-wrong-bg px-5 font-semibold text-wrong disabled:opacity-40">Delete what we&apos;ve learned</button>
          {consented && (
            <button disabled={busy} onClick={() => void act(async () => { await setConsent(child.id, false); return "Consent withdrawn. Today's adventure is off for " + child.name + "."; })}
              className="h-12 rounded-xl px-5 font-semibold text-muted underline disabled:opacity-40">Withdraw consent</button>
          )}
        </div>
      </section>
    </div>
  );
}

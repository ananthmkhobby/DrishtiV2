"use client";
import { useCallback, useEffect, useState } from "react";
import { acceptBuddyInvite, ApiError, endBuddy, makeBuddyInvite, parentBuddies, type BuddyList, type Child } from "@/lib/api";

const when = (iso: string) => new Date(iso).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });

/**
 * Buddies for one child: two grown-ups pair two children who know each other. One parent makes a code, the other types it. A child never
 * sees a code. On the street a buddy gets a "Buddy" badge; nobody ever sees a real name.
 */
export function BuddyEditor({ child }: { child: Child }) {
  const ready = !!child.multiplayer_ok && !!child.school_code;
  const [list, setList] = useState<BuddyList | null>(null);
  const [code, setCode] = useState<{ code: string; expires_at: string } | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => parentBuddies(child.id).then(setList).catch(() => setList(null)), [child.id]);
  useEffect(() => { if (ready) void load(); }, [ready, load]);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setError(""); setMsg("");
    try { await fn(); } catch (err) { setError(err instanceof ApiError ? err.message : "Something went wrong. Try again."); } finally { setBusy(false); }
  }

  if (!ready) {
    return (
      <section className="space-y-1 rounded-2xl bg-card p-4 ring-1 ring-line">
        <h4 className="font-semibold">Buddies</h4>
        <p className="text-sm text-muted">Add a school code and let {child.name} appear to classmates first (above). Buddies are classmates you choose together with another family.</p>
      </section>
    );
  }

  const full = !!list && list.buddies.length >= list.max;
  return (
    <section className="space-y-4 rounded-2xl bg-card p-4 ring-1 ring-line">
      <div>
        <h4 className="font-semibold">Buddies</h4>
        <p className="text-sm text-muted">
          A buddy is a friend from {child.name}&apos;s school whose grown-up agrees too. They get a &quot;Buddy&quot; badge on the street. Neither child sees a real name,
          and there is still no typing or chat. Buddies can send each other a few fixed taps, like a wave or \u201Cyour turn\u201D. You can end a pair at any time, and so can the other family.
        </p>
      </div>

      {list && list.buddies.length > 0 && (
        <ul className="space-y-2">
          {list.buddies.map((b) => (
            <li key={b.id} className="flex items-center justify-between gap-3 rounded-xl bg-paper p-3 ring-1 ring-line">
              <span><span className="font-semibold">{b.nickname}</span> <span className="text-sm text-muted">({b.avatar})</span></span>
              <button disabled={busy} onClick={() => { if (window.confirm(`End this buddy pair? ${child.name} and ${b.nickname} will go back to being classmates.`)) void run(async () => { await endBuddy(b.id); setMsg("Pair ended."); await load(); }); }}
                className="h-10 rounded-xl px-4 text-sm font-semibold ring-1 ring-line disabled:opacity-40">End</button>
            </li>
          ))}
        </ul>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-2">
          <p className="text-sm font-semibold">Invite a buddy</p>
          {code ? (
            <div className="space-y-1">
              <p className="font-mono text-3xl font-bold tracking-widest" aria-label={`Code ${code.code.split("").join(" ")}`}>{code.code}</p>
              <p className="text-sm text-muted">Give this to the other child&apos;s grown-up. It works once, until {when(code.expires_at)}.</p>
            </div>
          ) : list?.pending_invite_until ? (
            <p className="text-sm text-muted">You made a code that is still open until {when(list.pending_invite_until)}. A new code replaces it.</p>
          ) : null}
          <button disabled={busy || full} onClick={() => run(async () => { setCode(await makeBuddyInvite(child.id)); await load(); })}
            className="h-12 rounded-xl bg-ink px-5 font-semibold text-white disabled:opacity-40">{code || list?.pending_invite_until ? "Make a new code" : "Make a code"}</button>
          {full && <p className="text-sm text-muted">{child.name} has {list?.max} buddies. End one to add another.</p>}
        </div>

        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void run(async () => { const b = await acceptBuddyInvite(child.id, typed); setTyped(""); setMsg(`${child.name} and ${b.nickname} are buddies now.`); await load(); }); }}>
          <label className="block text-sm font-semibold" htmlFor={`buddy-code-${child.id}`}>I have a code from another family</label>
          <input id={`buddy-code-${child.id}`} value={typed} onChange={(e) => setTyped(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))} maxLength={6} inputMode="text" autoCapitalize="characters" autoComplete="off"
            placeholder="6 characters" className="h-12 w-full rounded-xl bg-paper px-3 font-mono text-lg tracking-widest ring-1 ring-line" />
          <button disabled={busy || typed.length !== 6 || full} className="h-12 rounded-xl bg-ink px-5 font-semibold text-white disabled:opacity-40">Pair {child.name}</button>
        </form>
      </div>

      {msg && <p role="status" className="text-sm font-semibold text-good">{msg}</p>}
      {error && <p role="alert" className="text-wrong">{error}</p>}
    </section>
  );
}

"use client";
import { useCallback, useEffect, useState } from "react";
import { avatarEmoji } from "@/components/Avatar";
import { townApprove, townEnable, townEnd, townFriends, townJoin, townLog, townMakeCode, type Child, type TownChild } from "@/lib/api";
import { Badge, Button, Field, Sheet, inputCls } from "./ui";
import type { Notify } from "./shared";

type Entry = { kind: "entered" | "met" | "said"; with: string | null; detail: string | null; at: string | null };
const when = (iso: string | null) => (iso ? new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z").toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "");

/** Namma Bengaluru for one child: the switch, friend codes, requests to approve, current friends, and what happened there. */
export function FriendsSheet({ kid, notify, onClose }: { kid: Child; notify: Notify; onClose: () => void }) {
  const [info, setInfo] = useState<TownChild | null>(null);
  const [log, setLog] = useState<Entry[]>([]);
  const [code, setCode] = useState<string | null>(null);
  const [theirs, setTheirs] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setInfo((await townFriends()).find((c) => c.child_id === kid.id) ?? null);
      setLog(await townLog(kid.id));
    } catch { notify("I couldn't load the friends list.", "wrong"); }
  }, [kid.id, notify]);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- load the list when the panel opens
  useEffect(() => { load(); }, [load]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true);
    try { await fn(); notify(ok); await load(); } catch (e) { notify(e instanceof Error ? e.message : "That didn't work.", "wrong"); } finally { setBusy(false); }
  }

  return (
    <Sheet title={`${kid.name}'s neighbourhood`} sub="Namma Bengaluru: meet friends on the idle screen" onClose={onClose}>
      <section className="pro-card space-y-3 p-5">
        <label className="flex items-center justify-between gap-4">
          <span><span className="block font-semibold">Let {kid.name} visit Namma Bengaluru</span>
            <span className="text-sm text-muted">Off by default. When it is off, nobody can see {kid.name} and {kid.name} sees nobody.</span></span>
          <input type="checkbox" className="size-6 accent-[#4338ca]" checked={!!info?.enabled} disabled={!info || busy}
            onChange={(e) => act(() => townEnable(kid.id, e.target.checked), e.target.checked ? "Namma Bengaluru is on." : "Namma Bengaluru is off.")} />
        </label>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
          <li>Children never type to each other. They pick from ten fixed phrases like “Namaste!”.</li>
          <li>Friends see only a made-up nickname (like “Sunny Mango”), a picture and a spot on the street. They can only see your child if your child chooses to be seen.</li>
          <li>A friendship needs a parent on each side to agree, even when the children meet in the street. Friends can send each other short maths challenges. You can end any friendship at any time.</li>
        </ul>
      </section>

      <section className="pro-card space-y-3 p-5">
        <h3 className="font-semibold">Add a friend</h3>
        <p className="text-sm text-muted">Make a code, then give it to the other parent yourself. When they type it, you will see a request here to approve.</p>
        <Button variant="soft" disabled={busy} onClick={async () => { try { setCode((await townMakeCode(kid.id)).code); } catch { notify("Couldn't make a code.", "wrong"); } }}>Make a friend code for {kid.name}</Button>
        {code && <p className="pro-in rounded-2xl bg-[#f3f2fe] p-4 text-center font-mono text-3xl font-semibold tracking-[0.25em] text-blue" aria-label="Friend code">{code}</p>}
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); act(async () => { const r = await townJoin(kid.id, theirs); setTheirs(""); return r; }, "Request sent. The other family needs to approve."); }}>
          <Field label="Or type another parent's code"><input className={inputCls + " font-mono uppercase tracking-widest"} value={theirs} maxLength={12} onChange={(e) => setTheirs(e.target.value.toUpperCase())} placeholder="CODE" /></Field>
          <Button disabled={busy || theirs.length < 4}>Send request</Button>
        </form>
      </section>

      <section className="pro-card space-y-3 p-5">
        <h3 className="font-semibold">Friends and requests</h3>
        {info && info.friends.length === 0 && <p className="text-sm text-muted">No friends yet.</p>}
        <ul className="space-y-2">
          {info?.friends.map((f) => (
            <li key={f.id} className="flex items-center gap-3 rounded-xl bg-paper p-3">
              <span className="text-2xl" aria-hidden>{avatarEmoji(f.avatar)}</span>
              <span className="flex-1"><span className="font-semibold">{f.name}</span>{" "}
                {f.state === "active" && <Badge tone="good">Friends</Badge>}{f.state === "approve_ask" && <Badge tone="check">{kid.name} asked to be friends</Badge>}{f.state === "needs_you" && <Badge tone="check">Wants to be friends</Badge>}{f.state === "waiting_for_them" && <Badge>Waiting for their parent</Badge>}</span>
              {f.state === "approve_ask" && <Button size="sm" disabled={busy} onClick={() => act(() => townApprove(f.id), `Sent to ${f.name}'s family. They need to say yes too.`)}>Let them ask</Button>}
              {f.state === "needs_you" && <Button size="sm" disabled={busy} onClick={() => act(() => townApprove(f.id), `${f.name} and ${kid.name} are friends now.`)}>Approve</Button>}
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => act(() => townEnd(f.id), f.state === "active" ? "Friendship ended." : "Request removed.")}>{f.state === "active" ? "End" : f.state === "needs_you" || f.state === "approve_ask" ? "Decline" : "Cancel"}</Button>
            </li>
          ))}
        </ul>
      </section>

      <section className="pro-card space-y-3 p-5">
        <h3 className="font-semibold">What {kid.name} did there</h3>
        {log.length === 0 && <p className="text-sm text-muted">Nothing yet.</p>}
        <ul className="space-y-1.5 text-sm">
          {log.map((e, i) => (
            <li key={i} className="flex justify-between gap-3"><span>{e.kind === "entered" ? "Went into Namma Bengaluru" : e.kind === "met" ? `Met ${e.with}` : `Said “${e.detail}”`}</span><span className="shrink-0 text-muted">{when(e.at)}</span></li>
          ))}
        </ul>
      </section>
    </Sheet>
  );
}

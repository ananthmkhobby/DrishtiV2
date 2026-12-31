"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { familyLinkCode, linkTablet, listDevices, removeDevice, setToken, signOutAllDevices, type LinkedDevice } from "@/lib/api";
import { Button, Icon, PageHeader } from "./ui";
import type { Notify } from "./shared";

export function DevicesView({ notify, onSignOut }: { notify: Notify; onSignOut: () => void }) {
  const [code, setCode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [devices, setDevices] = useState<LinkedDevice[] | null>(null);
  const reload = useCallback(() => { listDevices().then(setDevices).catch(() => setDevices([])); }, []);
  useEffect(() => { reload(); }, [reload]);

  async function remove(d: LinkedDevice) {
    if (!window.confirm(`Remove "${d.label}"? It will stop working straight away, and can be linked again with a new code.`)) return;
    try { await removeDevice(d.id); notify(`${d.label} was removed.`); reload(); } catch (e) { notify(e instanceof Error ? e.message : "Couldn't remove it.", "wrong"); }
  }
  async function removeAll() {
    if (!window.confirm("Sign out every tablet? Each one stops working until you link it again with a new code. This tablet too.")) return;
    try { await signOutAllDevices(); setToken("device", null); notify("Every tablet was signed out."); reload(); } catch (e) { notify(e instanceof Error ? e.message : "Couldn't sign them out.", "wrong"); }
  }

  async function useThisTablet() {
    setBusy(true);
    try {
      const { code } = await familyLinkCode();
      setToken("device", (await linkTablet(code, "This device")).access_token);
      reload();
      notify("This tablet is linked. Your children can start from its home screen.");
    } catch (e) {
      notify(e instanceof Error ? e.message : "Couldn't link this tablet.", "wrong");
    } finally { setBusy(false); }
  }
  async function another() {
    try { setCode((await familyLinkCode()).code); } catch (e) { notify(e instanceof Error ? e.message : "Couldn't make a code.", "wrong"); }
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Devices & account" sub="Link tablets and manage how you sign in." />
      <section className="pro-card space-y-5 p-6">
        <div className="flex items-start gap-4">
          <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#eceafd] text-blue"><Icon name="tablet" className="size-6" /></span>
          <div>
            <h2 className="text-lg font-semibold tracking-tight">Tablets</h2>
            <p className="text-sm text-muted">A linked tablet shows your children&apos;s profiles. Only link devices you trust.</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-3">
          <Button onClick={useThisTablet} disabled={busy}>Use this tablet for my children</Button>
          <Button variant="soft" onClick={another}>Link another tablet</Button>
        </div>
        <div>
          <h3 className="text-sm font-semibold tracking-wide text-muted uppercase">Linked tablets</h3>
          {devices === null ? <p className="mt-2 text-sm text-muted">Loading…</p>
            : devices.length === 0 ? <p className="mt-2 text-sm text-muted">None yet. Tablets linked from now on appear here. Older ones may not be listed; &ldquo;Sign out every tablet&rdquo; removes those too.</p>
            : (
              <ul className="mt-2 divide-y divide-line rounded-2xl border border-line">
                {devices.map((d) => (
                  <li key={d.id} className="flex items-center gap-3 p-3.5">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-semibold">{d.label}</span>
                      <span className="block truncate text-sm text-muted">
                        {[d.description, d.last_seen_at ? `last used ${new Date(d.last_seen_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}` : "not used yet"].filter(Boolean).join(" · ")}
                      </span>
                    </span>
                    <Button variant="soft" size="sm" onClick={() => remove(d)}>Remove</Button>
                  </li>
                ))}
              </ul>
            )}
          <button onClick={removeAll} className="mt-3 text-sm font-semibold text-wrong hover:underline">Sign out every tablet</button>
        </div>
        {code && (
          <div className="pro-in rounded-2xl bg-[#f3f2fe] p-5 text-center">
            <p className="font-mono text-4xl font-semibold tracking-[0.3em] text-blue" aria-label="Link code">{code}</p>
            <p className="mt-2 text-sm text-muted">Type this on the other tablet within 15 minutes. It works once.</p>
          </div>
        )}
      </section>

      <section className="pro-card divide-y divide-line">
        <Row icon="shield" title="Privacy policy" body="What we collect, who handles it and your choices." href="/privacy" />
        <Row icon="file" title="Terms and conditions" body="The rules for using Drishti." href="/terms" />
        <Row icon="home" title="Open the kids' screen" body="Go to the tablet home screen on this device." href="/" />
      </section>

      <Button variant="danger" icon="out" onClick={onSignOut}>Sign out</Button>
    </div>
  );
}

function Row({ icon, title, body, href }: { icon: string; title: string; body: string; href: string }) {
  return (
    <Link href={href} className="flex items-center gap-4 p-5 transition hover:bg-[#fafbfe]">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-paper text-muted"><Icon name={icon} /></span>
      <span className="min-w-0 flex-1"><span className="block font-semibold">{title}</span><span className="block text-sm text-muted">{body}</span></span>
      <span className="text-muted" aria-hidden>›</span>
    </Link>
  );
}

"use client";
import { useState } from "react";
import Link from "next/link";
import { familyLinkCode, linkTablet, setToken } from "@/lib/api";
import { Button, Icon, PageHeader } from "./ui";
import type { Notify } from "./shared";

export function DevicesView({ notify, onSignOut }: { notify: Notify; onSignOut: () => void }) {
  const [code, setCode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function useThisTablet() {
    setBusy(true);
    try {
      const { code } = await familyLinkCode();
      setToken("device", (await linkTablet(code)).access_token);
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

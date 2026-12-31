"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { getToken, guardianHomework, guardianLogin, whatsappLogin, independence, listChildren, setToken, tonight, type ChildProgress } from "@/lib/api";
import { Button, Icon, Toast, inputCls } from "./ui";
import { loadChild, type Family } from "./shared";
import { OverviewView } from "./OverviewView";
import { HomeworkView } from "./HomeworkView";
import { ChildrenView, ProgressSheet } from "./ChildrenView";
import { BooksView } from "./BooksView";
import { DevicesView } from "./DevicesView";

export default function GuardianPage() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage is only readable after mount
    setSignedIn(!!getToken("guardian"));
  }, []);
  if (signedIn === null) return null;
  return (
    <div className="pro min-h-dvh">
      {signedIn
        ? <Dashboard onSignOut={() => { setToken("guardian", null); setSignedIn(false); }} />
        : <Login onDone={() => setSignedIn(true)} />}
    </div>
  );
}

function Logo({ light }: { light?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <span className={`grid size-9 place-items-center rounded-xl ${light ? "bg-white/15 text-white ring-1 ring-white/25" : "bg-blue text-white shadow-[0_4px_12px_-2px_rgba(67,56,202,0.5)]"}`}><Icon name="eye" className="size-5" /></span>
      <span className={`text-lg font-semibold tracking-tight ${light ? "text-white" : ""}`}>Drishti</span>
    </span>
  );
}

function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [wa, setWa] = useState(false); // sign in with a code sent on WhatsApp (families registered by QR have no password)
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      setToken("guardian", (wa ? await whatsappLogin(phone, code) : await guardianLogin(email, password)).access_token);
      onDone();
    } catch {
      setError(wa ? "That code is wrong or has expired. Send \"login\" on WhatsApp for a new one." : "That email and password don't match. Please try again.");
      setBusy(false);
    }
  }
  return (
    <main className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <section className="pro-hero relative hidden flex-col justify-between overflow-hidden p-12 text-white lg:flex">
        <div className="pointer-events-none absolute -right-24 -bottom-24 size-96 rounded-full bg-white/10 blur-3xl" aria-hidden />
        <Logo light />
        <div className="max-w-md space-y-5">
          <h1 className="text-5xl leading-[1.08] font-semibold tracking-tight">A calmer evening for the whole family.</h1>
          <p className="text-lg text-white/75">See how your child is really doing, send homework from your phone, and step in only when it helps.</p>
        </div>
        <ul className="space-y-2 text-sm text-white/70">
          <li className="flex items-center gap-2"><Icon name="check" className="size-4" />Your child does the thinking, Drishti only guides</li>
          <li className="flex items-center gap-2"><Icon name="check" className="size-4" />Answers stay hidden until they have really tried</li>
          <li className="flex items-center gap-2"><Icon name="check" className="size-4" />Made for children, with you in control</li>
        </ul>
      </section>
      <section className="flex flex-col justify-center px-6 py-12 sm:px-14">
        <div className="mx-auto w-full max-w-sm space-y-8">
          <div className="lg:hidden"><Logo /></div>
          <div>
            <h2 className="text-3xl font-semibold tracking-tight">Welcome back</h2>
            <p className="mt-1.5 text-[15px] text-muted">Sign in to the parent area.</p>
          </div>
          <form onSubmit={submit} className="space-y-4">
            {wa ? (<>
              <p className="rounded-xl bg-blue/10 px-3.5 py-2.5 text-sm">On WhatsApp, send the word <b>login</b> to the Drishti number. You&apos;ll get a 6-digit code.</p>
              <label className="block space-y-1.5"><span className="text-sm font-semibold">Your WhatsApp number</span>
                <input className={inputCls} type="tel" inputMode="tel" placeholder="The number you registered with" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} required /></label>
              <label className="block space-y-1.5"><span className="text-sm font-semibold">Code</span>
                <input className={inputCls} inputMode="numeric" maxLength={8} placeholder="123456" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required /></label>
            </>) : (<>
            <label className="block space-y-1.5"><span className="text-sm font-semibold">Email</span>
              <input className={inputCls} type="email" placeholder="you@example.com" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
            <label className="block space-y-1.5"><span className="flex justify-between text-sm font-semibold">Password
              <button type="button" onClick={() => setShow(!show)} className="font-medium text-blue hover:underline">{show ? "Hide" : "Show"}</button></span>
              <input className={inputCls} type={show ? "text" : "password"} placeholder="Your password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
            </>)}
            {error && <p role="alert" className="rounded-xl bg-wrong-bg px-3.5 py-2.5 text-sm font-medium text-wrong">{error}</p>}
            <Button size="lg" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
          </form>
          <button type="button" onClick={() => { setWa(!wa); setError(""); }} className="w-full text-center text-sm font-semibold text-blue hover:underline">{wa ? "Use email and password instead" : "Registered with the QR code? Sign in with WhatsApp"}</button>
          <p className="text-center text-sm text-muted">New here? <Link href="/register" className="font-semibold text-blue hover:underline">Create your family</Link> · <Link href="/" className="font-semibold text-blue hover:underline">Kids&apos; screen</Link></p>
        </div>
      </section>
    </main>
  );
}

type View = "overview" | "homework" | "books" | "children" | "devices";
const NAV: { id: View; label: string; icon: string }[] = [
  { id: "overview", label: "Overview", icon: "home" },
  { id: "homework", label: "Homework", icon: "tasks" },
  { id: "books", label: "Books", icon: "book" },
  { id: "children", label: "Children", icon: "users" },
  { id: "devices", label: "Devices", icon: "tablet" },
];

function Dashboard({ onSignOut }: { onSignOut: () => void }) {
  const [family, setFamily] = useState<Family>({ loaded: false, children: [], homework: [], evening: [], indep: {} });
  const [view, setView] = useState<View>("overview");
  const [compose, setCompose] = useState<"homework" | "concept">("homework");
  const [sheet, setSheet] = useState<{ id: string; data: ChildProgress | null } | null>(null);
  const [toast, setToast] = useState<{ message: string; tone: "good" | "wrong" } | null>(null);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((t) => t + 1), []);
  const notify = useCallback((message: string, tone: "good" | "wrong" = "good") => setToast({ message, tone }), []);

  useEffect(() => {
    let live = true;
    const load = async () => {
      const [children, h, t] = await Promise.all([listChildren("guardian"), guardianHomework(), tonight()]);
      const pairs = await Promise.all(children.map(async (c) => [c.id, await independence(c.id).catch(() => null)] as const));
      if (!live) return;
      setFamily({ loaded: true, children, homework: h.homework, evening: t.children, indep: Object.fromEntries(pairs.filter((p) => p[1])) as Family["indep"] });
    };
    load().catch(() => onSignOut());
    const id = setInterval(() => load().catch(() => undefined), 10000);
    return () => { live = false; clearInterval(id); };
  }, [tick, onSignOut]);

  const openProgress = useCallback(async (id: string) => {
    setSheet({ id, data: null });
    try { setSheet({ id, data: await loadChild(id) }); } catch (e) { setSheet(null); notify(e instanceof Error ? e.message : "Couldn't load progress.", "wrong"); }
  }, [notify]);

  const go = (v: "homework" | "children", c?: "homework" | "concept") => { if (c) setCompose(c); setView(v); window.scrollTo({ top: 0 }); };
  const pick = (v: View) => { setView(v); window.scrollTo({ top: 0 }); };

  return (
    <>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-line bg-white p-5 lg:flex">
        <div className="px-2 py-1"><Logo /></div>
        <nav className="mt-8 flex flex-1 flex-col gap-1" aria-label="Main">
          {NAV.map((n) => (
            <button key={n.id} onClick={() => pick(n.id)} aria-current={view === n.id ? "page" : undefined}
              className={`flex items-center gap-3 rounded-xl px-3 py-2.5 text-[15px] font-semibold transition ${view === n.id ? "bg-[#eceafd] text-blue" : "text-muted hover:bg-paper hover:text-ink"}`}>
              <Icon name={n.icon} />{n.label}
            </button>
          ))}
        </nav>
        <div className="space-y-1 border-t border-line pt-4">
          <Link href="/" className="flex items-center gap-3 rounded-xl px-3 py-2.5 text-[15px] font-semibold text-muted hover:bg-paper hover:text-ink"><Icon name="tablet" />Kids&apos; screen</Link>
          <button onClick={onSignOut} className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-[15px] font-semibold text-muted hover:bg-paper hover:text-ink"><Icon name="out" />Sign out</button>
        </div>
      </aside>

      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-white/85 px-5 py-3 backdrop-blur lg:hidden">
        <Logo />
        <button onClick={onSignOut} aria-label="Sign out" className="grid size-9 place-items-center rounded-full text-muted hover:bg-paper"><Icon name="out" /></button>
      </header>

      <main className="lg:pl-64">
        <div className="mx-auto max-w-5xl px-5 py-6 pb-28 sm:px-8 lg:py-10 lg:pb-12" key={view}>
          <div className="pro-in">
            {view === "overview" && <OverviewView family={family} openProgress={openProgress} go={go} />}
            {view === "homework" && <HomeworkView family={family} initialCompose={compose} notify={notify} refresh={refresh} />}
            {view === "books" && <BooksView family={family} notify={notify} />}
            {view === "children" && <ChildrenView family={family} notify={notify} refresh={refresh} openProgress={openProgress} />}
            {view === "devices" && <DevicesView notify={notify} onSignOut={onSignOut} />}
          </div>
        </div>
      </main>

      <nav className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t border-line bg-white/90 px-1 pt-1.5 pb-[max(0.5rem,env(safe-area-inset-bottom))] backdrop-blur lg:hidden" aria-label="Main">
        {NAV.map((n) => (
          <button key={n.id} onClick={() => pick(n.id)} aria-current={view === n.id ? "page" : undefined}
            className={`flex flex-col items-center gap-0.5 rounded-xl py-1.5 text-[11px] font-semibold ${view === n.id ? "text-blue" : "text-muted"}`}>
            <span className={`grid h-7 w-12 place-items-center rounded-full transition ${view === n.id ? "bg-[#eceafd]" : ""}`}><Icon name={n.icon} className="size-[22px]" /></span>{n.label}
          </button>
        ))}
      </nav>

      {sheet && <ProgressSheet data={sheet.data} onClose={() => setSheet(null)} />}
      {toast && <Toast message={toast.message} tone={toast.tone} onClose={() => setToast(null)} />}
    </>
  );
}

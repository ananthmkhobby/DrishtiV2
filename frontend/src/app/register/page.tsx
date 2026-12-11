"use client";
import { useState } from "react";
import Link from "next/link";
import { ApiError, registerFamily, type Registered } from "@/lib/api";
import { Button, Field, Icon, inputCls } from "@/app/guardian/ui";

/** Where the QR code in the box lands. A parent registers the family and gets the code to type on the device. */
type Kid = { name: string; age: string; grade: string; school: string };
const blank = (): Kid => ({ name: "", age: "", grade: "", school: "" });

function Logo({ light }: { light?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <span className={`grid size-9 place-items-center rounded-xl ${light ? "bg-white/15 text-white ring-1 ring-white/25" : "bg-blue text-white shadow-[0_4px_12px_-2px_rgba(67,56,202,0.5)]"}`}><Icon name="eye" className="size-5" /></span>
      <span className={`text-lg font-semibold tracking-tight ${light ? "text-white" : ""}`}>Drishti</span>
    </span>
  );
}

function Shell({ children, step }: { children: React.ReactNode; step: 1 | 2 }) {
  return (
    <div className="pro min-h-dvh">
      <main className="grid min-h-dvh lg:grid-cols-[0.9fr_1.1fr]">
        <aside className="pro-hero relative hidden flex-col justify-between overflow-hidden p-12 text-white lg:sticky lg:top-0 lg:flex lg:h-dvh lg:self-start">
          <div className="pointer-events-none absolute -right-24 -bottom-24 size-96 rounded-full bg-white/10 blur-3xl" aria-hidden />
          <Logo light />
          <div className="max-w-sm space-y-6">
            <h1 className="text-4xl leading-[1.1] font-semibold tracking-tight">Set up your family in about a minute.</h1>
            <ol className="space-y-4">
              {[["Tell us about you and your children", 1], ["Type the code on your Drishti device", 2], ["Send Hi on WhatsApp to confirm", 2]].map(([t, s], i) => (
                <li key={i} className={`flex items-center gap-3 ${step >= (s as number) && (i === 0 || step === 2) ? "text-white" : "text-white/55"}`}>
                  <span className={`grid size-7 shrink-0 place-items-center rounded-full text-sm font-semibold ${step === 2 || i === 0 && step === 1 ? "bg-white text-blue" : "bg-white/15"}`}>{i + 1}</span>
                  <span className="text-[15px]">{t}</span>
                </li>
              ))}
            </ol>
          </div>
          <p className="text-sm text-white/60">Your children&apos;s details are only used to run Drishti for your family.</p>
        </aside>
        <section className="flex flex-col px-5 py-8 sm:px-12 lg:py-12">
          <div className="mx-auto w-full max-w-xl flex-1">
            <div className="mb-8 flex items-center justify-between lg:hidden"><Logo /><span className="text-sm font-medium text-muted">Step {step} of 2</span></div>
            {children}
          </div>
        </section>
      </main>
    </div>
  );
}

export default function Register() {
  const [name, setName] = useState("");
  const [place, setPlace] = useState("");
  const [phone, setPhone] = useState("");
  const [kids, setKids] = useState<Kid[]>([blank()]);
  const [terms, setTerms] = useState(false);
  const [privacy, setPrivacy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<Registered | null>(null);

  const setCount = (n: number) => setKids((k) => Array.from({ length: n }, (_, i) => k[i] ?? blank()));
  const setKid = (i: number, patch: Partial<Kid>) => setKids((k) => k.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      setDone(await registerFamily({
        name, place, phone, accepted_terms: terms, accepted_privacy: privacy,
        children: kids.map((k) => ({ name: k.name, age: Number(k.age), grade: k.grade, school: k.school })),
      }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  if (done) return <Shell step={2}><Success r={done} /></Shell>;

  return (
    <Shell step={1}>
      <div className="mb-8">
        <h2 className="text-3xl font-semibold tracking-tight">Welcome to Drishti</h2>
        <p className="mt-1.5 text-[15px] text-muted">Tell us about your family. Already registered? <Link href="/guardian" className="font-semibold text-blue hover:underline">Sign in</Link></p>
      </div>
      <form onSubmit={submit} className="space-y-6">
        <section className="pro-card space-y-4 p-5 sm:p-6">
          <h3 className="text-lg font-semibold tracking-tight">About you</h3>
          <Field label="Your name"><input className={inputCls} placeholder="Full name" autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Place"><input className={inputCls} placeholder="City or town" autoComplete="address-level2" required value={place} onChange={(e) => setPlace(e.target.value)} /></Field>
          <Field label="WhatsApp number" hint="Use the number you'll message on WhatsApp. It's how we know it's you.">
            <input className={inputCls} type="tel" inputMode="tel" placeholder="+91 98765 43210" autoComplete="tel" required value={phone} onChange={(e) => setPhone(e.target.value)} />
          </Field>
        </section>

        <section className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <h3 className="text-lg font-semibold tracking-tight">Your children</h3>
            <label className="flex items-center gap-2 text-sm font-medium whitespace-nowrap text-muted">
              How many?
              <select className={`${inputCls} h-10 w-20`} value={kids.length} onChange={(e) => setCount(Number(e.target.value))}>
                {[1, 2, 3, 4, 5, 6].map((n) => <option key={n}>{n}</option>)}
              </select>
            </label>
          </div>
          {kids.map((k, i) => (
            <fieldset key={i} className="pro-card space-y-4 p-5 sm:p-6">
              <legend className="sr-only">Child {i + 1}</legend>
              <p className="flex items-center gap-2 text-sm font-semibold text-blue"><span className="grid size-6 place-items-center rounded-full bg-[#eceafd] text-xs">{i + 1}</span>Child {i + 1}</p>
              <Field label="Name"><input className={inputCls} placeholder="First name" required value={k.name} onChange={(e) => setKid(i, { name: e.target.value })} /></Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Age"><input className={inputCls} type="number" inputMode="numeric" min={2} max={19} placeholder="8" required value={k.age} onChange={(e) => setKid(i, { age: e.target.value })} /></Field>
                <Field label="Grade / class"><input className={inputCls} placeholder="3" required value={k.grade} onChange={(e) => setKid(i, { grade: e.target.value })} /></Field>
              </div>
              <Field label="School"><input className={inputCls} placeholder="School name" required value={k.school} onChange={(e) => setKid(i, { school: e.target.value })} /></Field>
            </fieldset>
          ))}
        </section>

        <section className="pro-card space-y-4 p-5 text-[15px] sm:p-6">
          <label className="flex items-start gap-3">
            <input type="checkbox" className="mt-0.5 size-5 accent-[#4338ca]" checked={terms} onChange={(e) => setTerms(e.target.checked)} />
            <span>I accept the <Link href="/terms" target="_blank" className="font-semibold text-blue hover:underline">Terms and Conditions</Link>.</span>
          </label>
          <label className="flex items-start gap-3">
            <input type="checkbox" className="mt-0.5 size-5 accent-[#4338ca]" checked={privacy} onChange={(e) => setPrivacy(e.target.checked)} />
            <span>I have read the <Link href="/privacy" target="_blank" className="font-semibold text-blue hover:underline">Privacy Policy</Link> and agree to my children&apos;s details being stored for this.</span>
          </label>
        </section>

        {error && <p role="alert" className="rounded-xl bg-wrong-bg px-4 py-3 text-sm font-medium text-wrong">{error}</p>}
        <Button size="lg" className="w-full" disabled={busy || !terms || !privacy}>{busy ? "Saving…" : "Create my family"}</Button>
        <p className="pb-4 text-center text-xs text-muted">You&apos;ll get a one-time code to type on your Drishti device.</p>
      </form>
    </Shell>
  );
}

function Success({ r }: { r: Registered }) {
  const [copied, setCopied] = useState(false);
  const until = new Date(r.expires_at).toLocaleDateString(undefined, { day: "numeric", month: "long" });
  const copy = async () => { try { await navigator.clipboard.writeText(r.code); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch { /* the code is on screen to copy by hand */ } };
  return (
    <div className="pro-in space-y-8">
      <div>
        <span className="mb-4 grid size-12 place-items-center rounded-2xl bg-good-bg text-good"><Icon name="check" className="size-6" /></span>
        <h2 className="text-3xl font-semibold tracking-tight">You&apos;re registered</h2>
        <p className="mt-1.5 text-[15px] text-muted">Type this code on your Drishti device.</p>
      </div>
      <div className="pro-card space-y-3 p-6 text-center">
        <p aria-label="Your code" className="font-mono text-5xl font-semibold tracking-[0.25em] text-blue">{r.code}</p>
        <p className="text-sm text-muted">Works once, until {until}. Take a screenshot or write it down.</p>
        <Button variant="soft" size="sm" onClick={copy}>{copied ? "Copied" : "Copy code"}</Button>
      </div>
      <ol className="pro-card divide-y divide-line">
        {[
          <>Switch on Drishti and connect it to Wi-Fi.</>,
          <>Type the code above when the device asks.</>,
          <>Send <b>Hi</b> on WhatsApp{r.whatsapp_number ? <> to <b>+{r.whatsapp_number}</b></> : ""}, from the phone number you registered.{r.whatsapp_link && <> <a href={r.whatsapp_link} className="font-semibold text-blue hover:underline">Open WhatsApp</a></>}</>,
        ].map((t, i) => (
          <li key={i} className="flex items-start gap-4 p-5 text-[15px]">
            <span className="grid size-7 shrink-0 place-items-center rounded-full bg-[#eceafd] text-sm font-semibold text-blue">{i + 1}</span>
            <span className="pt-0.5">{t}</span>
          </li>
        ))}
      </ol>
      <Link href="/guardian" className="block text-center text-sm font-semibold text-blue hover:underline">Go to the parent area</Link>
    </div>
  );
}

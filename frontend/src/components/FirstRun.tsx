import { Buddy } from "@/components/Buddy";

const STEPS = ["Wi-Fi", "Code", "WhatsApp"];

/** The classic frame for the three first-run steps: a small buddy, a progress line, a serif title and a gold-edged panel. */
export function FirstRun({ step, title, sub, children }: { step: 1 | 2 | 3; title: string; sub?: React.ReactNode; children: React.ReactNode }) {
  return (
    <main className="kid-classic flex h-full flex-col items-center overflow-y-auto px-6 py-10">
      <div className="my-auto flex w-full max-w-md flex-col gap-8">
        <div className="classic-rise flex flex-col items-center gap-4 text-center">
          <div className="w-20"><Buddy mood="happy" /></div>
          <ol className="flex items-center gap-3" aria-label={`Step ${step} of 3`}>
            {STEPS.map((s, i) => (
              <li key={s} className="flex items-center gap-3">
                <span className={`eyebrow text-[0.68rem] ${i + 1 === step ? "" : i + 1 < step ? "opacity-70" : "opacity-35"}`} aria-current={i + 1 === step ? "step" : undefined}>
                  {i + 1 < step ? "✓ " : ""}{s}
                </span>
                {i < STEPS.length - 1 && <span className="h-px w-6 bg-[#d4af6a]/40" aria-hidden />}
              </li>
            ))}
          </ol>
          <h1 className="serif text-5xl tracking-tight text-[#f6efdd]">{title}</h1>
          <div className="gold-rule w-32" />
          {sub && <p className="serif text-xl leading-snug text-[#f6efdd]/75 italic">{sub}</p>}
        </div>
        <div className="classic-rise space-y-4" style={{ animationDelay: "0.12s" }}>{children}</div>
      </div>
    </main>
  );
}

export const goldBtn = "h-14 w-full rounded-full bg-gradient-to-b from-[#e9d4a1] to-[#b8924a] text-sm font-semibold tracking-[0.2em] text-[#1a1405] uppercase shadow-[0_10px_24px_-10px_rgba(212,175,106,0.8)] transition active:scale-[0.98] disabled:opacity-30";
export const ghostBtn = "h-12 w-full rounded-full text-sm tracking-[0.18em] text-[#e9d4a1]/80 uppercase transition hover:text-[#e9d4a1] disabled:opacity-40";
export const classicInput = "h-16 w-full rounded-2xl border border-[#d4af6a]/40 bg-[#f6efdd]/[0.06] px-5 text-xl text-[#f6efdd] placeholder:text-[#f6efdd]/35 outline-none transition focus:border-[#d4af6a] focus:bg-[#f6efdd]/10";

import Link from "next/link";

/** Shared frame for the Terms and Privacy pages. Remove the banner only after a lawyer has approved the text. */
export function Legal({ title, updated, children }: { title: string; updated: string; children: React.ReactNode }) {
  return (
    <div className="pro min-h-dvh">
    <main className="mx-auto max-w-2xl space-y-5 px-5 py-10 text-[16px] leading-relaxed [&_h2]:mt-8 [&_h2]:text-xl [&_h2]:font-semibold [&_h2]:tracking-tight [&_li]:ml-6 [&_li]:list-disc [&_ul]:space-y-1.5">
      <Link href="/register" className="text-sm font-semibold text-blue hover:underline">← Back</Link>
      <h1 className="text-4xl font-semibold tracking-tight">{title}</h1>
      <p className="rounded-xl bg-check-bg px-4 py-3 text-sm font-medium text-check">
        DRAFT for legal review. Text in [square brackets] must be filled in or confirmed before launch. This is not legal advice.
      </p>
      <p className="text-muted">Last updated: {updated}</p>
      {children}
      <Link href="/register" className="block pt-4 font-semibold text-blue hover:underline">Back to registration</Link>
    </main>
    </div>
  );
}

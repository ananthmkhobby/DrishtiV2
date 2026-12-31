"use client";
import { useEffect, useState } from "react";
import { getLearning, type Learning } from "@/lib/api";

/**
 * How a child is learning, in plain sentences: what is going well, what is still being built, and how they like to learn.
 * Never a score, a rank or a label, and never shown to other children.
 */
export function LearningInsights({ childId }: { childId: string }) {
  const [data, setData] = useState<Learning | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    getLearning(childId).then((d) => { if (live) setData(d); }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [childId]);

  if (failed) return <p className="text-sm text-muted">Couldn&apos;t load this just now.</p>;
  if (!data) return <p className="text-sm text-muted">Loading…</p>;
  if (!data.has_data) return <p className="text-muted">Nothing to show yet. Once they have played Market Day or made some deliveries, you will see what is going well here.</p>;
  return (
    <div className="space-y-3">
      {data.subjects.map((s) => (
        <div key={s.subject} className="rounded-2xl bg-paper p-4 ring-1 ring-line">
          <h4 className="text-lg font-semibold">{s.title}</h4>
          {s.note && <p className="mt-1 rounded-xl bg-[#e9efff] px-3 py-2 text-[#1f3a7a]">{s.note}</p>}
          {s.strong.length > 0 && <p className="mt-2"><b className="text-good">Going well:</b> {s.strong.join(", ")}.</p>}
          {s.building.length > 0 && <p className="mt-1"><b className="text-[#8a5a00]">Still building:</b> {s.building.join(", ")}.</p>}
          {s.strong.length === 0 && s.building.length === 0 && !s.note && <p className="mt-1 text-muted">Still getting to know where to start.</p>}
        </div>
      ))}
      {data.subjects.length === 0 && data.habits.length === 0 && <p className="text-muted">Still getting to know where to start. A few more answers and this will show what is going well.</p>}
      {data.habits.length > 0 && (
        <ul className="list-disc space-y-1 pl-6">
          {data.habits.map((h) => <li key={h}>{h}</li>)}
        </ul>
      )}
      <p className="text-sm text-muted">{data.note}</p>
    </div>
  );
}

"use client";
import { Avatar } from "@/components/Avatar";
import { Badge, Button, Empty, Icon, SectionTitle, Skeleton, dueInfo } from "./ui";
import { CoachBlock } from "./ChildrenView";
import { dayPart, greeting, type Family } from "./shared";

const LEVEL = {
  ok: { tone: "good", label: "All good" },
  nudge: { tone: "check", label: "Needs a nudge" },
  help: { tone: "wrong", label: "Could use you" },
} as const;

export function OverviewView({ family, openProgress, go }: { family: Family; openProgress: (id: string) => void; go: (view: "homework" | "children", compose?: "homework" | "concept") => void }) {
  const { children, homework, evening, indep, loaded } = family;
  const open = homework.filter((h) => h.children.some((c) => c.status !== "done"));
  const soon = open.filter((h) => { const d = dueInfo(h.due_on); return d && (d.tone === "wrong" || d.tone === "check"); });
  const pcts = children.map((c) => indep[c.id]?.this_week).filter((t) => t && t.total > 0).map((t) => t!.independent_pct ?? 0);
  const avg = pcts.length ? Math.round(pcts.reduce((a, b) => a + b, 0) / pcts.length) : null;
  const names = children.map((c) => c.name);

  return (
    <div className="space-y-8">
      <section className="pro-hero relative overflow-hidden rounded-3xl p-6 text-white shadow-[0_20px_40px_-20px_rgba(36,26,122,0.6)] sm:p-8">
        <div className="pointer-events-none absolute -top-16 -right-10 size-64 rounded-full bg-white/10 blur-2xl" aria-hidden />
        <p className="text-sm font-medium text-white/70">{new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</p>
        <h1 className="mt-1 text-3xl leading-tight font-semibold tracking-tight sm:text-4xl">{greeting()}{names.length ? `, here is ${names.length === 1 ? names[0] + "'s" : "your family's"} ${dayPart()}` : ""}</h1>
        <p className="mt-2 max-w-lg text-[15px] text-white/75">
          {!loaded ? "Checking in…" : children.length === 0 ? "Add a child to get started."
            : open.length === 0 ? `Nothing is waiting. A calm ${dayPart()}.`
            : `${open.length} piece${open.length === 1 ? "" : "s"} of homework still open${soon.length ? `, ${soon.length} due soon` : ""}.`}
        </p>
        <div className="mt-6 flex flex-wrap gap-3">
          <Button variant="soft" icon="camera" onClick={() => go("homework", "homework")}>Forward homework</Button>
          <Button variant="primary" className="bg-white/15 shadow-none ring-1 ring-white/25 hover:bg-white/25" icon="spark" onClick={() => go("homework", "concept")}>Teach a concept</Button>
        </div>
      </section>

      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Children" value={loaded ? String(children.length) : "–"} icon="users" />
        <Stat label="Open homework" value={loaded ? String(open.length) : "–"} icon="book" />
        <Stat label="Due soon" value={loaded ? String(soon.length) : "–"} icon="clock" tone={soon.length ? "check" : undefined} />
        <Stat label="On their own" value={avg === null ? "–" : `${avg}%`} icon="spark" hint="this week" />
      </section>

      <section>
        <SectionTitle title="Tonight" sub="How each child's evening is going" />
        {!loaded ? <Skeleton className="h-40" /> : evening.length === 0 ? (
          <Empty icon="users" title="No one here yet" body="Add a child to see how their evening is going." action={<Button icon="plus" onClick={() => go("children")}>Add child</Button>} />
        ) : (
          <ul className="grid gap-4 lg:grid-cols-2">
            {evening.map((t) => (
              <li key={t.child.id} className="pro-card pro-in flex flex-col gap-4 p-5">
                <div className="flex items-center gap-3">
                  <Avatar name={t.child.avatar} size="md" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-lg font-semibold tracking-tight">{t.child.name}</p>
                    <Badge tone={LEVEL[t.level].tone} dot>{LEVEL[t.level].label}</Badge>
                  </div>
                  <Button variant="soft" size="sm" onClick={() => openProgress(t.child.id)}>Details</Button>
                </div>
                <p className="whitespace-pre-line rounded-2xl bg-paper p-4 text-[15px] leading-relaxed">{t.message}</p>
                {t.coach && <CoachBlock card={t.coach} />}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function Stat({ label, value, icon, hint, tone }: { label: string; value: string; icon: string; hint?: string; tone?: "check" }) {
  return (
    <div className="pro-card p-4">
      <div className="mb-3 flex items-center gap-2 text-muted">
        <span className={`grid size-8 place-items-center rounded-lg ${tone === "check" ? "bg-check-bg text-check" : "bg-[#eceafd] text-blue"}`}><Icon name={icon} className="size-[18px]" /></span>
        <span className="text-sm font-medium">{label}</span>
      </div>
      <p className="text-3xl font-semibold tracking-tight">{value}{hint && <span className="ml-1.5 text-sm font-normal text-muted">{hint}</span>}</p>
    </div>
  );
}

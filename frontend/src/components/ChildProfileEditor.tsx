"use client";
import { useState } from "react";
import { ApiError, INTERESTS, MAX_INTERESTS, updateChild, type Child } from "@/lib/api";

/** What a parent can tell us about their child, so examples fit them. Interests come from a fixed list; place is a city and a locality, never an address. */
export function ChildProfileEditor({ child, onSaved }: { child: Child; onSaved: (message: string) => void }) {
  const [interests, setInterests] = useState<string[]>(child.interests ?? []);
  const [city, setCity] = useState(child.city ?? "");
  const [area, setArea] = useState(child.area ?? "");
  const [school, setSchool] = useState(child.school_code ?? "");
  const [shown, setShown] = useState(!!child.multiplayer_ok);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const toggle = (tag: string) => setInterests((cur) => (cur.includes(tag) ? cur.filter((t) => t !== tag) : cur.length < MAX_INTERESTS ? [...cur, tag] : cur));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await updateChild(child.id, { interests, city: city.trim(), area: area.trim(), school_code: school.trim(), multiplayer_ok: shown && !!school.trim() });
      onSaved(`Saved ${child.name}'s profile.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} className="space-y-4 rounded-2xl bg-card p-4 ring-1 ring-line">
      <fieldset className="space-y-2">
        <legend className="font-semibold">Interests and hobbies <span className="text-sm font-normal text-muted">(up to {MAX_INTERESTS})</span></legend>
        <p className="text-sm text-muted">Examples in {child.name}&apos;s activities and chats are set around these. It never changes how hard anything is.</p>
        <div className="flex flex-wrap gap-2">
          {Object.entries(INTERESTS).map(([tag, label]) => {
            const on = interests.includes(tag);
            return (
              <button type="button" key={tag} onClick={() => toggle(tag)} aria-pressed={on}
                className={`h-10 rounded-full px-4 text-sm font-semibold ring-1 ring-line ${on ? "bg-ink text-white" : "bg-paper"}`}>{label}</button>
            );
          })}
        </div>
      </fieldset>

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm font-semibold">City
          <input value={city} onChange={(e) => setCity(e.target.value)} maxLength={40} placeholder="Bengaluru" className="h-12 w-full rounded-xl bg-paper px-3 text-base font-normal ring-1 ring-line" />
        </label>
        <label className="space-y-1 text-sm font-semibold">Area <span className="font-normal text-muted">(a locality, not an address)</span>
          <input value={area} onChange={(e) => setArea(e.target.value)} maxLength={40} placeholder="Jayanagar" className="h-12 w-full rounded-xl bg-paper px-3 text-base font-normal ring-1 ring-line" />
        </label>
      </div>

      <fieldset className="space-y-2">
        <legend className="font-semibold">Neighbourhood Lane with classmates</legend>
        <label className="space-y-1 text-sm font-semibold">School code <span className="font-normal text-muted">(your school gives you this)</span>
          <input value={school} onChange={(e) => setSchool(e.target.value.toUpperCase())} maxLength={20} placeholder="e.g. GREENWOOD-1" className="h-12 w-full rounded-xl bg-paper px-3 font-mono text-base font-normal ring-1 ring-line sm:w-64" />
        </label>
        <label className="flex items-start gap-3">
          <input type="checkbox" checked={shown && !!school.trim()} disabled={!school.trim()} onChange={(e) => setShown(e.target.checked)} className="mt-1.5 h-5 w-5" />
          <span>Let {child.name} appear to classmates on the street. They would see an avatar and a made-up nickname, only while {child.name} chooses to be visible.
            No names and no typing: classmates cannot chat. Only buddies you pair them with (below) can send each other a few fixed taps, like a wave.</span>
        </label>
      </fieldset>

      {error && <p role="alert" className="text-wrong">{error}</p>}
      <button disabled={busy} className="h-12 rounded-xl bg-ink px-6 font-semibold text-white disabled:opacity-40">Save profile</button>
    </form>
  );
}

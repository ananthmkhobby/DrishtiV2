/**
 * What a child can ask the street out loud. Only a short fixed list of things is understood, matched on the device by plain word matching: the words
 * are never sent to our servers or to an AI, and anything that does not match is simply ignored.
 */
export type Command =
  | { kind: "goto"; place: string }       // "take me to the library"
  | { kind: "where" }                     // "where am I", "what next", "repeat that"
  | { kind: "mode"; mode: "walk" | "cycle" | "auto" }
  | { kind: "metro" }
  | { kind: "wave" }                      // say hi to a buddy who is here
  | { kind: "quest" }                     // "start the quest"
  | { kind: "quiet" }                     // "stop", "be quiet"
  | { kind: "help" };

export interface Named { id: string; name: string; kind?: string }

const clean = (s: string) => s.toLowerCase().replace(/['’]s\b/g, "").replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim();
const STOP = new Set(["the", "a", "an", "at", "to", "of", "and", "shop", "store", "stall", "home", "house", "street", "road", "lane"]);

/** The best place named in what was said: all of its distinctive words are there (or its kind, like "library"). */
export function findPlace(said: string, places: Named[]): Named | null {
  const t = ` ${clean(said)} `;
  let best: { p: Named; score: number } | null = null;
  for (const p of places) {
    const words = clean(p.name).split(" ").filter((w) => w && !STOP.has(w));
    const hits = words.filter((w) => t.includes(` ${w} `) || t.includes(` ${w}s `));
    const byKind = p.kind && t.includes(` ${p.kind} `) ? 1 : 0;
    const score = words.length && hits.length === words.length ? hits.length + 1 : byKind;
    if (score > 0 && (!best || score > best.score)) best = { p, score };
  }
  return best?.p ?? null;
}

export function parseCommand(said: string, places: Named[]): Command | null {
  const t = clean(said);
  if (!t) return null;
  if (/\b(stop|quiet|silence|shush|mute)\b/.test(t)) return { kind: "quiet" };
  if (/\b(quest|mystery|detective)\b/.test(t)) return { kind: "quest" };
  if (/\b(wave|say hi|say hello|hello|hi buddy|hey buddy)\b/.test(t)) return { kind: "wave" };
  if (/\b(where am i|where do i go|where next|what next|what now|which way|repeat|again|directions?)\b/.test(t)) return { kind: "where" };
  if (/\bmetro|train\b/.test(t)) return { kind: "metro" };
  if (/\b(auto|rickshaw)\b/.test(t)) return { kind: "mode", mode: "auto" };
  if (/\b(cycle|bicycle|bike)\b/.test(t)) return { kind: "mode", mode: "cycle" };
  if (/\b(walk|on foot|get down|get off)\b/.test(t) && !/\bwalk to\b/.test(t)) return { kind: "mode", mode: "walk" };
  if (/\b(help|what can i say|commands)\b/.test(t)) return { kind: "help" };
  if (/\b(take me|go to|walk to|find|show me|let s go|lets go|i want to go)\b/.test(t)) {
    const p = findPlace(t, places);
    if (p) return { kind: "goto", place: p.id };
  }
  const p = findPlace(t, places);  // just the name of a place
  return p ? { kind: "goto", place: p.id } : null;
}

export const HELP_TEXT = "You can say: take me to the library. Where do I go? Call an auto. Take the metro. Wave. Start the quest. Or stop.";

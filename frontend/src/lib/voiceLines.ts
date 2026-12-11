import manifest from "./voiceLines.json";

/**
 * The buddy's fixed lines are recorded once with a warm Indian-English voice (backend/scripts/render_voice_lines.py)
 * and shipped as audio files, so they sound the same every time and play with no internet.
 * Anything not listed here (live chat replies) uses the device's own voice.
 */
const squash = (s: string) => s.replace(/\p{Extended_Pictographic}/gu, "").replace(/\s+/g, " ").trim().toLowerCase();

const BY_TEXT = new Map(manifest.lines.map((l) => [squash(l.text), l.id]));
const IDS = new Set(manifest.lines.map((l) => l.id));

/** Audio file for a recorded line, given its id ("wake") or its exact words; undefined if there is no recording. */
export function recordedLine(idOrText: string): string | undefined {
  const id = IDS.has(idOrText) ? idOrText : BY_TEXT.get(squash(idOrText));
  return id ? `/voice/${id}.mp3` : undefined;
}

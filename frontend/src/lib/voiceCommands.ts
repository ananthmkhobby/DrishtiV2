/**
 * Short spoken (or typed) commands the buddy obeys instead of answering: "homework", "let's learn", "mute", "bye".
 * Deliberately strict: only a whole short phrase counts, so "I want to learn about volcanoes" is a question for the
 * buddy, not the Learn button, and "what is homework" is not a command.
 */
export type VoiceCommand =
  | { kind: "mode"; mode: "chat" | "learn" | "curiosity" | "homework" | "history" }
  | { kind: "mute" } | { kind: "unmute" } | { kind: "bye" };

const LEAD = "(?:(?:please|can you|could you|will you|let'?s|lets|i want to|i wanna|i would like to|i'd like to|open|go to|go back to|switch to|take me to|start|begin|show me|show|the|my|time for|time to)\\s+)*";
const TAIL = "(?:\\s+(?:mode|time|now|please|section|corner|again|page))*";
const whole = (words: string) => new RegExp(`^${LEAD}(?:${words})${TAIL}$`);

const RULES: { re: RegExp; cmd: VoiceCommand }[] = [
  { re: whole("history|my history|my work|past work|past homework|old homework|revise|revision|revising|my notebook|what i did"), cmd: { kind: "mode", mode: "history" } },
  { re: whole("home ?work|do homework|do my homework|home work"), cmd: { kind: "mode", mode: "homework" } },
  { re: whole("learn|learning|study|studying|a book|a page|book|page"), cmd: { kind: "mode", mode: "learn" } },
  { re: whole("curious|curiosity|explore|ask questions?|ask you something|questions?"), cmd: { kind: "mode", mode: "curiosity" } },
  { re: whole("chat|chatting|talk|talking|play|home"), cmd: { kind: "mode", mode: "chat" } },
  { re: /^(?:please\s+)?(?:unmute|un mute|speak again|you can (?:talk|speak) now|talk again|turn (?:the )?(?:sound|voice) on)$/, cmd: { kind: "unmute" } },
  { re: /^(?:please\s+)?(?:mute|be quiet|quiet|shh+|hush|stop talking|stop speaking|silence|turn (?:the )?(?:sound|voice) off)$/, cmd: { kind: "mute" } },
  { re: /^(?:ok(?:ay)?\s+|well\s+)?(?:bye|bye bye|goodbye|good bye|see you(?: later| soon| tomorrow)?|i'?m done|i am done|that'?s all|finish|exit|sleep)$/, cmd: { kind: "bye" } },
];

export function parseCommand(input: string): VoiceCommand | null {
  const t = input.toLowerCase().replace(/[.,!?;:"“”]/g, " ").replace(/\s+/g, " ").trim();
  if (!t || t.split(" ").length > 8) return null;
  return RULES.find((r) => r.re.test(t))?.cmd ?? null;
}

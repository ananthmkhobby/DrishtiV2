/**
 * What a student can say to a phone on a stand while their hands are busy writing.
 * Deliberately strict, like voiceCommands.ts: only a short whole phrase counts, so "what is a hint" or a sentence of
 * thinking aloud ("I'll check the sign again") never triggers anything. Showing the answer is NOT a spoken command:
 * giving up on a question should take a deliberate tap.
 */
export type StandCommand = "hint" | "check" | "next" | "repeat" | "simpler" | "stop";

const LEAD = "(?:(?:hey |ok |okay |please |drishti |can you |could you |i need a |i want a |give me a |give me the |let me have a )*)";
const whole = (words: string) => new RegExp(`^${LEAD}(?:${words})(?: please| now| again)?$`);

const RULES: { re: RegExp; cmd: StandCommand }[] = [
  { re: whole("hint|hints|a hint|help|help me|i need help|i'?m stuck|i am stuck|i don'?t know|i do not know|i dont know|i don'?t know it|no idea|i have no idea|not sure|i'?m not sure|idk|i dunno|dunno"), cmd: "hint" },
  { re: whole("check|check my work|check this|check it|look|look now|look at this|have a look|take a look|i'?m done|i am done|done|finished|i'?ve finished|i have finished|ready|how is this|is this right|is it right"), cmd: "check" },
  { re: whole("next|next question|skip|skip this|skip it|move on|go on"), cmd: "next" },
  { re: whole("repeat|say that again|say it again|read it again|read the question|read the question again|what'?s the question|what is the question|again"), cmd: "repeat" },
  { re: whole("simpler|explain|explain it|explain again|explain it again|explain simply|explain it simply|explain it simpler|say it simpler|i don'?t understand|i do not understand|i didn'?t understand|i don'?t get it|i do not get it|make it simpler|in simple words|in simpler words"), cmd: "simpler" },
  { re: whole("stop|stop for now|that'?s all|that is all|bye|goodbye|good bye|end|end session|i'?m done for today|i am done for today"), cmd: "stop" },
];

export function parseStandCommand(input: string): StandCommand | null {
  const t = input.toLowerCase().replace(/[.,!?;:"“”]/g, " ").replace(/\s+/g, " ").trim();
  if (!t || t.split(" ").length > 7) return null;
  return RULES.find((r) => r.re.test(t))?.cmd ?? null;
}

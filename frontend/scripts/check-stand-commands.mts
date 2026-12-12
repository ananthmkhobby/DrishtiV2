import { parseStandCommand } from "../src/lib/standCommands.ts";
import { speakable } from "../src/lib/speakable.ts";
const yes: [string, string][] = [
  ["hint", "hint"], ["give me a hint", "hint"], ["I need help", "hint"], ["I'm stuck", "hint"], ["Hey Drishti, hint please", "hint"],
  ["I don't know", "hint"], ["I do not know", "hint"], ["no idea", "hint"], ["idk", "hint"], ["not sure", "hint"],
  ["check", "check"], ["check my work", "check"], ["I'm done", "check"], ["done", "check"], ["is this right", "check"], ["Okay, look now", "check"], ["finished", "check"],
  ["next", "next"], ["next question", "next"], ["skip", "next"],
  ["repeat", "repeat"], ["say that again", "repeat"], ["read the question", "repeat"], ["what's the question", "repeat"], ["again", "repeat"],
  ["simpler", "simpler"], ["explain it simpler", "simpler"], ["I don't understand", "simpler"], ["explain again", "simpler"], ["I do not get it", "simpler"],
  ["stop", "stop"], ["stop for now", "stop"], ["goodbye", "stop"], ["I'm done for today", "stop"],
];
const no = ["I don't know why iron rusts", "I know the answer", "explain how rust forms on iron", "I understand now", "what does simpler mean", "what is a hint", "I will check the sign again", "the next term is x squared", "this is hard", "show me the answer", "tell me the answer", "I think the answer is twelve", "why is it negative",
  "skip to the end of the book", "", "  ", "hint hint hint hint hint hint hint hint", "my friend is stuck on this", "look at the board and then write the next step"];
let bad = 0;
for (const [s, want] of yes) { const got = parseStandCommand(s); if (got !== want) { bad++; console.log("WRONG", JSON.stringify(s), "->", got, "wanted", want); } }
for (const s of no) { const got = parseStandCommand(s); if (got) { bad++; console.log("SHOULD NOT MATCH", JSON.stringify(s), got); } }
const says: [string, string][] = [["Find x^2 + 3x", "Find x squared, plus, 3x"], ["sqrt(16) = 4", "square root of 16, equals 4"], ["3/4 of 20", "3 over 4 of 20"], ["2^5", "2 to the power 5"]];
for (const [a, want] of says) { const got = speakable(a); if (got !== want) { bad++; console.log("SPEAK", JSON.stringify(a), "->", JSON.stringify(got), "wanted", JSON.stringify(want)); } }
console.log(bad ? `${bad} problems` : `all ${yes.length + no.length} stand command checks passed`);
process.exit(bad ? 1 : 0);

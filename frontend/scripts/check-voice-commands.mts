import { parseCommand } from "../src/lib/voiceCommands.ts";
const yes: [string, unknown][] = [
 ["homework", {kind:"mode",mode:"homework"}], ["Open homework!", {kind:"mode",mode:"homework"}], ["let's do my homework", {kind:"mode",mode:"homework"}], ["Homework time", {kind:"mode",mode:"homework"}], ["Please go to home work.", {kind:"mode",mode:"homework"}],
 ["let's learn", {kind:"mode",mode:"learn"}], ["learn mode", {kind:"mode",mode:"learn"}], ["I want to study", {kind:"mode",mode:"learn"}], ["show me a page", {kind:"mode",mode:"learn"}],
 ["my history", {kind:"mode",mode:"history"}], ["let's revise", {kind:"mode",mode:"history"}], ["show my past homework", {kind:"mode",mode:"history"}], ["open my work", {kind:"mode",mode:"history"}],
 ["curiosity", {kind:"mode",mode:"curiosity"}], ["let's explore", {kind:"mode",mode:"curiosity"}], ["I want to ask questions", {kind:"mode",mode:"curiosity"}],
 ["let's chat", {kind:"mode",mode:"chat"}], ["go back to talking", {kind:"mode",mode:"chat"}],
 ["mute", {kind:"mute"}], ["Be quiet!", {kind:"mute"}], ["stop talking", {kind:"mute"}], ["unmute", {kind:"unmute"}], ["you can talk now", {kind:"unmute"}],
 ["bye", {kind:"bye"}], ["Bye bye!", {kind:"bye"}], ["okay goodbye", {kind:"bye"}], ["see you tomorrow", {kind:"bye"}], ["I'm done", {kind:"bye"}],
];
const no = ["what is history", "tell me about world history", "I did my work yesterday", "I want to learn about volcanoes", "what is homework", "tell me a joke", "why is the sky blue", "how do I mute a phone", "my homework is hard, can you help me with fractions please", "", "   ", "the bye bye song is sad because it ends", "play a game about space", "bye bye bye bye bye bye bye bye bye bye"];
let bad = 0;
for (const [s, want] of yes) { const got = parseCommand(s); if (JSON.stringify(got) !== JSON.stringify(want)) { bad++; console.log("WRONG", JSON.stringify(s), "->", JSON.stringify(got), "wanted", JSON.stringify(want)); } }
for (const s of no) { const got = parseCommand(s); if (got) { bad++; console.log("SHOULD NOT MATCH", JSON.stringify(s), JSON.stringify(got)); } }
console.log(bad ? `${bad} problems` : `all ${yes.length + no.length} voice command checks passed`);
process.exit(bad ? 1 : 0);

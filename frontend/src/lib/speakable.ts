/** Makes a maths/science line read out loud sensibly: "x^2" -> "x squared". Only for speech; the screen keeps the original. */
export function speakable(text: string): string {
  return text
    .replace(/\^2\b/g, " squared").replace(/\^3\b/g, " cubed").replace(/\^\(?(-?\w+)\)?/g, " to the power $1")
    .replace(/\bsqrt\s*\(?/gi, "square root of ").replace(/\broot\s*\(/gi, "root of ").replace(/[()]/g, " ")
    .replace(/\s*\/\s*/g, " over ").replace(/\s*\*\s*/g, " times ").replace(/(\d)\s*x\s*(\d)/g, "$1 times $2")
    .replace(/\s*=\s*/g, " equals ").replace(/\s+-\s+/g, " minus ").replace(/\s*\+\s*/g, " plus ")
    .replace(/\s+/g, " ").trim();
}

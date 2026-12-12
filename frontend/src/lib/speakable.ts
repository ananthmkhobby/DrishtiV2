/**
 * Makes a maths/science line read out loud the way a teacher would say it. Only for speech; the screen keeps the original.
 * "2H2 + O2 → 2H2O" becomes "2 H 2, plus O 2, gives, 2 H 2 O" with a pause at each comma, and well-known
 * formulae are said by name ("H2O" -> "water", "NaCl" -> "sodium chloride").
 */
const ELEMENTS: Record<string, string> = {
  H: "hydrogen", He: "helium", Li: "lithium", Be: "beryllium", B: "boron", C: "carbon", N: "nitrogen", O: "oxygen", F: "fluorine", Ne: "neon",
  Na: "sodium", Mg: "magnesium", Al: "aluminium", Si: "silicon", P: "phosphorus", S: "sulphur", Cl: "chlorine", Ar: "argon", K: "potassium",
  Ca: "calcium", Cr: "chromium", Mn: "manganese", Fe: "iron", Co: "cobalt", Ni: "nickel", Cu: "copper", Zn: "zinc", Br: "bromine", Ag: "silver",
  Sn: "tin", I: "iodine", Au: "gold", Hg: "mercury", Pb: "lead", Ba: "barium",
};
const COMPOUNDS: Record<string, string> = {
  H2O: "water", CO2: "carbon dioxide", CO: "carbon monoxide", NaCl: "sodium chloride", HCl: "hydrochloric acid", H2SO4: "sulphuric acid",
  HNO3: "nitric acid", NaOH: "sodium hydroxide", KOH: "potassium hydroxide", CaO: "calcium oxide", CaCO3: "calcium carbonate",
  "Ca(OH)2": "calcium hydroxide", NH3: "ammonia", CH4: "methane", O2: "oxygen", H2: "hydrogen", N2: "nitrogen", Cl2: "chlorine", O3: "ozone",
  MgO: "magnesium oxide", Fe2O3: "iron oxide", ZnO: "zinc oxide", CuO: "copper oxide", CuSO4: "copper sulphate", FeSO4: "ferrous sulphate",
  ZnSO4: "zinc sulphate", AgNO3: "silver nitrate", AgCl: "silver chloride", Na2CO3: "sodium carbonate", NaHCO3: "sodium hydrogen carbonate",
  KMnO4: "potassium permanganate", H2O2: "hydrogen peroxide", C6H12O6: "glucose", C2H5OH: "ethanol", Pb3O4: "red lead", Fe3O4: "iron oxide, the black one", H2S: "hydrogen sulphide", SO2: "sulphur dioxide", SO3: "sulphur trioxide", NO2: "nitrogen dioxide", Al2O3: "aluminium oxide", AlCl3: "aluminium chloride", "Pb(NO3)2": "lead nitrate", KI: "potassium iodide", PbI2: "lead iodide", KNO3: "potassium nitrate", MgCl2: "magnesium chloride", FeCl3: "ferric chloride", "Fe2(SO4)3": "ferric sulphate", CaCl2: "calcium chloride", "Al(OH)3": "aluminium hydroxide", HBr: "hydrobromic acid", C2H4: "ethene", C2H2: "ethyne", C2H6: "ethane", C3H8: "propane",
  PbO: "lead oxide", MnO2: "manganese dioxide", BaCl2: "barium chloride", Na2SO4: "sodium sulphate", ZnCO3: "zinc carbonate",
};
const STATE: Record<string, string> = { s: "solid", l: "liquid", g: "gas", aq: "aqueous" };

/** Said by name when known; otherwise each element by name with its count: "Fe3O4" -> "iron 3, oxygen 4". */
function formula(f: string): string {
  if (COMPOUNDS[f]) return COMPOUNDS[f];
  const out: string[] = [];
  for (const m of f.matchAll(/([A-Z][a-z]?)(\d*)|([()])(\d*)/g)) {
    if (m[1]) out.push(`${ELEMENTS[m[1]] ?? m[1]}${m[2] ? " " + m[2] : ""}`);
    else if (m[3] === ")" && m[4]) out.push(`all times ${m[4]}`);
  }
  return out.join(", ");
}

// An optional coefficient, then a formula made of element symbols, then an optional state symbol: "2HCl(aq)", "Fe3O4", "Ca(OH)2", "Mg".
const TERM = /(?<![A-Za-z])(\d{0,2})((?:[A-Z][a-z]?\d*|\((?:[A-Z][a-z]?\d*)+\)\d*)+)(?:\(([a-z]{1,2})\))?(?![a-z])/g;

function isFormula(tok: string, neighbours: boolean, coefficient: string): boolean {
  const els = tok.match(/[A-Z][a-z]?/g) ?? [];
  if (!els.length || !els.every((e) => ELEMENTS[e])) return false;
  if (tok in COMPOUNDS || /\d|\(/.test(tok) || els.length > 1) return true;
  return neighbours || coefficient !== "";   // a bare symbol ("Mg", "I", "S") only inside an equation, never in ordinary prose ("I", "C")
}

export function speakable(text: string): string {
  let t = text;
  // Word-spelled compounds followed by a state symbol: "Zinc carbonate(s)" -> "Zinc carbonate, solid"
  t = t.replace(/(?<=[a-z\)])\s*\((s|l|g|aq)\)/g, (_m, st: string) => `, ${STATE[st]},`);
  // Arrows and signs, so the sentence has a teacher's rhythm: "A plus B, gives, C"
  t = t.replace(/\s*(?:→|⟶|->|=>|⇌|⇒)\s*/g, " ⟶ ").replace(/\s*↑\s*/g, " ↑ ").replace(/\s*↓\s*/g, " ↓ ");
  t = t.replace(TERM, (m, coef: string, f: string, st: string | undefined, off: number, whole: string) => {
    const before = whole.slice(Math.max(0, off - 3), off), after = whole.slice(off + m.length, off + m.length + 3);
    const near = /[+⟶]\s*$/.test(before) || /^\s*[+⟶↑↓]/.test(after);
    if (!isFormula(f, near, coef)) return m;
    const say = [coef, formula(f)].filter(Boolean).join(" ");
    return st && STATE[st] ? `${say}, ${STATE[st]},` : say;
  });
  t = t.replace(/ ⟶ /g, ", gives, ").replace(/\s*↑/g, ", a gas escapes,").replace(/\s*↓/g, ", a precipitate forms,");
  t = t.replace(/\^2\b/g, " squared").replace(/\^3\b/g, " cubed").replace(/\^\(?(-?\w+)\)?/g, " to the power $1")
    .replace(/\bsqrt\s*\(?/gi, "square root of ").replace(/\broot\s*\(/gi, "root of ").replace(/[()]/g, ", ")
    .replace(/\s*\/\s*/g, " over ").replace(/\s*\*\s*/g, " times ").replace(/(\d)\s*x\s*(\d)/g, "$1 times $2")
    .replace(/\s*=\s*/g, " equals ").replace(/\s+-\s+/g, " minus ").replace(/\s*\+\s*/g, ", plus, ")
    .replace(/(\d)\s*°\s*C\b/g, "$1 degrees Celsius").replace(/\s*%/g, " percent");
  // Breathing room: a pause after sentences and after a colon so it never runs on.
  t = t.replace(/([.?!])\s+/g, "$1 … ").replace(/:\s+/g, ": … ").replace(/,(\s*,)+/g, ",").replace(/\s+/g, " ").replace(/\s+,/g, ",");
  return t.trim();
}

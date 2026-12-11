/**
 * Getting around town: where a child can walk, the way from here to there, and the directions in words.
 * Pure functions on the town the server sends (see backend app/services/town.py): no THREE, no React, so it can be tested on its own.
 *
 * The lane runs east-west (x grows to the east). z is the distance across: the lane is |z| <= laneHalf, shops are to the north (z < 0),
 * houses to the south (z > 0). Cross streets run north and south through the lane.
 */

export interface Pt { x: number; z: number }
export interface TownStreet { id: string; name: string; x: number }
export interface TownBounds { north: number; south: number; lane_half_width: number; cross_half_width: number; place_offset: number }
export interface TownPlace { id: string; name: string; kind: string; emoji: string; street: string; street_name: string; x: number; z: number; side?: string }
/** A footbridge across the lake from one cross street to another: x0 to x1 along it, z across (negative is north), half its width. */
export interface TownBridge { id: string; name: string; kn: string; x0: number; x1: number; z: number; half: number }
export interface Town { bounds: TownBounds; streets: TownStreet[]; places: TownPlace[]; bridges?: TownBridge[] }

const EPS = 0.01;

/** The cross street whose pavement this point is on, or null on the lane (or anywhere else). */
export function corridorAt(p: Pt, town: Town, slack = 0.3): TownStreet | null {
  if (Math.abs(p.z) <= town.bounds.lane_half_width) return null;
  return town.streets.find((s) => Math.abs(p.x - s.x) <= town.bounds.cross_half_width + slack && p.z >= town.bounds.north && p.z <= town.bounds.south) ?? null;
}

/** The bridge whose deck this point is on (inset by `inset` from its rails), or null. */
export function bridgeAt(p: Pt, town: Town | null, inset = 0): TownBridge | null {
  return town?.bridges?.find((b) => p.x >= b.x0 && p.x <= b.x1 && Math.abs(p.z - b.z) <= b.half - inset) ?? null;
}

/** Can a child stand here? On the lane, on a cross street, or on the bridge. Nowhere else: not inside the shops, not in the lake. */
export function walkable(p: Pt, town: Town, streetLen: number): boolean {
  if (p.x < -2 || p.x > streetLen - 4) return false;
  if (bridgeAt(p, town, 0.1)) return true;
  if (Math.abs(p.z) <= town.bounds.lane_half_width) return true;
  return town.streets.some((s) => Math.abs(p.x - s.x) <= town.bounds.cross_half_width && p.z >= town.bounds.north + 2 && p.z <= town.bounds.south - 2);
}

/** The nearest spot that can be walked on: a tap on a shop wall goes to the pavement in front of it. */
export function nearestWalkable(p: Pt, town: Town, streetLen: number): Pt {
  if (walkable(p, town, streetLen)) return p;
  const lane = { x: Math.min(Math.max(p.x, -2 + 0.02), streetLen - 4 - 0.02), z: Math.min(Math.max(p.z, -town.bounds.lane_half_width + 0.02), town.bounds.lane_half_width - 0.02) };
  let best = lane, bd = Math.hypot(p.x - lane.x, p.z - lane.z);
  for (const s of town.streets) {
    const h = town.bounds.cross_half_width - 0.02; // a hair inside the edge, so the point really is on the pavement
    const c = { x: Math.min(Math.max(p.x, s.x - h), s.x + h), z: Math.min(Math.max(p.z, town.bounds.north + 2), town.bounds.south - 2) };
    const d = Math.hypot(p.x - c.x, p.z - c.z);
    if (d < bd) { best = c; bd = d; }
  }
  for (const b of town.bridges ?? []) {
    const c = { x: Math.min(Math.max(p.x, b.x0), b.x1), z: Math.min(Math.max(p.z, b.z - b.half + 0.12), b.z + b.half - 0.12) };
    const d = Math.hypot(p.x - c.x, p.z - c.z);
    if (d < bd) { best = c; bd = d; }
  }
  return best;
}

/**
 * The waypoints from here to there, along the streets only: out of a side street to the lane, along it, and into the other side street.
 * The first point is NOT the start (the child is already there); the last is the destination.
 */
export function planRoute(from: Pt, to: Pt, town: Town): Pt[] {
  const bf = corridorAt(from, town) ? null : bridgeAt(from, town), bt = corridorAt(to, town) ? null : bridgeAt(to, town);
  if (bf || bt) { // on the bridge, or going onto it: by the end of the bridge nearest, along the deck
    const end = (b: TownBridge, q: Pt) => ({ x: Math.abs(q.x - b.x0) <= Math.abs(q.x - b.x1) ? b.x0 : b.x1, z: b.z });
    if (bf && bt && bf === bt) return [to];
    if (bf) { const e = end(bf, to), rest = planRoute(e, to, town); return Math.abs(e.x - from.x) < EPS ? rest : [e, ...rest]; }
    const b = bt!, e = end(b, from), lead = planRoute(from, e, town);
    return Math.abs(e.x - to.x) < EPS ? lead : [...lead, to];
  }
  const cf = corridorAt(from, town), ct = corridorAt(to, town);
  for (const b of town.bridges ?? []) { // two streets the bridge joins, both up at the lake: cross by the bridge, not back down to the lane
    const sa = town.streets.find((st) => Math.abs(st.x - b.x0) < EPS), sb = town.streets.find((st) => Math.abs(st.x - b.x1) < EPS);
    if (cf && ct && sa && sb && cf !== ct && [cf, ct].every((c) => c === sa || c === sb) && from.z <= b.z + 6 && to.z <= b.z + 6) {
      const first = cf === sa ? { x: b.x0, z: b.z } : { x: b.x1, z: b.z }, second = cf === sa ? { x: b.x1, z: b.z } : { x: b.x0, z: b.z };
      return [first, second, to].filter((q, i, a) => Math.abs(q.x - (i ? a[i - 1].x : from.x)) + Math.abs(q.z - (i ? a[i - 1].z : from.z)) > EPS);
    }
  }
  const pts: Pt[] = [];
  if (cf && cf !== ct) pts.push({ x: cf.x, z: 0 });
  if (ct && cf !== ct) pts.push({ x: ct.x, z: 0 });
  pts.push(to);
  const out: Pt[] = [];
  let prev = from;
  for (const p of pts) {
    if (Math.abs(p.x - prev.x) + Math.abs(p.z - prev.z) > EPS) { out.push(p); prev = p; }
  }
  return out.length ? out : [to];
}

export interface Guidance {
  /** steps (about one unit each) to the next waypoint */
  steps: number;
  /** steps to the end of the whole route */
  total: number;
  /** a sentence a child can follow */
  text: string;
  /** the next place to head for */
  next: Pt;
  /** what to do at the next waypoint, if it is a turn */
  turn: "left" | "right" | null;
}

const cross = (a: Pt, b: Pt) => a.x * b.z - a.z * b.x; // positive: b is clockwise of a, seen from above with north up, so a turn to the right
const unit = (a: Pt, b: Pt): Pt => { const d = Math.hypot(b.x - a.x, b.z - a.z) || 1; return { x: (b.x - a.x) / d, z: (b.z - a.z) / d }; };
const heading = (h: Pt) => (Math.abs(h.x) >= Math.abs(h.z) ? (h.x > 0 ? "east" : "west") : h.z > 0 ? "south" : "north");

/** What street a stretch of the walk is on, in words. */
function streetName(p: Pt, q: Pt, town: Town, laneName: (x: number) => string): string {
  const mid = { x: (p.x + q.x) / 2, z: (p.z + q.z) / 2 };
  const c = corridorAt(mid, town, 0.6);
  return c ? c.name : bridgeAt(mid, town)?.name ?? laneName(mid.x);
}

/**
 * Directions from a position along a route (waypoints, as from planRoute), for the place they end at.
 * "Walk 40 steps, then turn left onto Temple Street." / "Walk 12 steps. Sri Ganesh Sweets is on your right."
 */
export function guide(pos: Pt, route: Pt[], town: Town, dest: TownPlace | null, laneName: (x: number) => string = () => "the lane"): Guidance | null {
  if (!route.length) return null;
  const next = route[0];
  const steps = Math.round(Math.hypot(next.x - pos.x, next.z - pos.z));
  let total = steps;
  for (let i = 0; i < route.length - 1; i++) total += Math.round(Math.hypot(route[i + 1].x - route[i].x, route[i + 1].z - route[i].z));
  const h1 = unit(pos, next);
  if (route.length > 1) {
    const h2 = unit(next, route[1]);
    const c = cross(h1, h2);
    if (Math.abs(c) > 0.5) {
      const turn = c > 0 ? "right" : "left";
      const onto = streetName(next, route[1], town, laneName);
      const walk = steps <= 2 ? "Turn" : `Walk ${steps} steps, then turn`;
      return { steps, total, text: `${walk} ${turn} onto ${onto}.`, next, turn };
    }
  }
  if (steps <= 3) return { steps, total, text: dest ? `You're at ${dest.name}.` : "You're here.", next, turn: null };
  let side = "";
  if (dest && dest.side && route.length === 1 && Math.abs(next.z - pos.z) > Math.abs(next.x - pos.x)) {
    const offset: Pt = { x: dest.side === "east" ? 1 : -1, z: 0 };
    side = ` ${dest.name} is on your ${cross(h1, offset) > 0 ? "right" : "left"}.`;
  }
  return { steps, total, text: `Keep walking ${heading(h1)} for ${steps} steps.${side}`, next, turn: null };
}

import type { Pt, Town } from "./route";

/**
 * The rules of the road for the vehicles in the street (the child's cycle and auto, and the traffic): where they may go, which side they
 * keep to, when they must stop. Pure functions on the town the server sends: no THREE, no React, so they can be tested on their own.
 *
 * Geometry (world units): the lane's carriageway is |z| <= ROAD_HALF; the kerb and the footpath are beyond it, and the shops are behind
 * the footpath. Cross streets are roads from end to end, |x - street.x| <= cross_half_width. A zebra crossing lies just east of each
 * junction, and a traffic signal guards it for both directions.
 */

/** The bridge whose deck (inset by `inset` from the rails) holds this point. Kept here so this file imports nothing but types and runs in plain Node. */
const bridgeAt = (p: Pt, town: Town | null, inset = 0) => town?.bridges?.find((b) => p.x >= b.x0 && p.x <= b.x1 && Math.abs(p.z - b.z) <= b.half - inset) ?? null;

export type Wheels = "cycle" | "auto";
export type Light = "green" | "amber" | "red";

export const ROAD_HALF = 3.9;
/** India drives on the left: eastbound (+x) in the far lane (z < 0), westbound in the near lane. */
export const LANE_Z = 2.3;

/**
 * What room a child's vehicle needs. hw: half its width (it must stay this far inside the kerb); r: the circle round it that must not
 * touch another vehicle or a person; front: how far its nose is ahead of the child, which is where it must stop at a line.
 */
export const BODY: Record<Wheels, { hw: number; r: number; front: number }> = {
  cycle: { hw: 0.45, r: 1.4, front: 1.3 },
  auto: { hw: 1.0, r: 3.0, front: 3.0 },
};

const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);

/** Which way a vehicle faces its lane: +1 east (far lane), -1 west (near lane). */
export const laneFor = (dir: number) => (dir >= 0 ? -LANE_Z : LANE_Z);

/** In a junction: where a cross street meets the lane. Lanes and keep-left do not apply here. */
export function inJunction(x: number, town: Town | null, slack = 0.6): boolean {
  return !!town?.streets.some((s) => Math.abs(x - s.x) <= town.bounds.cross_half_width + slack);
}

/** Can a vehicle with half-width `hw` be here, wholly on a road? Not on the footpath, not in a shop, not in the lake. */
export function onRoad(p: Pt, town: Town | null, len: number, hw = 0): boolean {
  if (p.x < -2 || p.x > len - 4) return false;
  if (Math.abs(p.z) <= ROAD_HALF - hw) return true;
  if (bridgeAt(p, town, hw)) return true; // the lake bridge is wide enough for a cycle or an auto, one at a time
  return !!town?.streets.some((s) => Math.abs(p.x - s.x) <= town.bounds.cross_half_width - hw && p.z >= town.bounds.north + 2 && p.z <= town.bounds.south - 2);
}

/** The nearest spot a vehicle can stand on: a tap on the footpath or a shop wall goes to the kerb in front of it. */
export function nearestRoad(p: Pt, town: Town | null, len: number, hw = 0): Pt {
  if (onRoad(p, town, len, hw)) return p;
  const zr = ROAD_HALF - hw - 0.02;
  let best: Pt = { x: clamp(p.x, -2 + 0.02, len - 4 - 0.02), z: clamp(p.z, -zr, zr) };
  let bd = Math.hypot(p.x - best.x, p.z - best.z);
  for (const s of town?.streets ?? []) {
    const h = town!.bounds.cross_half_width - hw - 0.02;
    const c = { x: clamp(p.x, s.x - h, s.x + h), z: clamp(p.z, town!.bounds.north + 2.02, town!.bounds.south - 2.02) };
    const d = Math.hypot(p.x - c.x, p.z - c.z);
    if (d < bd) { best = c; bd = d; }
  }
  for (const b of town?.bridges ?? []) {
    const hz = b.half - hw - 0.02;
    if (hz <= 0) continue;
    const c = { x: clamp(p.x, b.x0, b.x1), z: clamp(p.z, b.z - hz, b.z + hz) };
    const d = Math.hypot(p.x - c.x, p.z - c.z);
    if (d < bd) { best = c; bd = d; }
  }
  return best;
}

/** On the bridge, a vehicle must go slowly: it is narrow, people are on it, and there is water on both sides. */
export function onBridge(p: Pt, town: Town | null): boolean { return !!bridgeAt(p, town); }

/**
 * Where a vehicle heading for `to` should aim: on a road, and on the lane, in the left-hand lane for the way it is going.
 * A point in a junction or a cross street keeps its own z.
 */
export function driveTarget(from: Pt, to: Pt, town: Town | null, len: number, hw = 0): Pt {
  const d = nearestRoad(to, town, len, hw);
  if (Math.abs(d.z) <= ROAD_HALF - hw && !inJunction(d.x, town)) return { x: d.x, z: laneFor(d.x - from.x) };
  return d;
}

// ── traffic signals and zebra crossings ──────────────────────────────────────

/** One full round of a signal, in seconds: green, then amber, then red. Each junction's round starts at a different moment. */
export const SIGNAL = { cycle: 22, green: 13, amber: 2 } as const;

export function lightAt(t: number, i: number): Light {
  const k = (((t + i * 7.3) % SIGNAL.cycle) + SIGNAL.cycle) % SIGNAL.cycle;
  return k < SIGNAL.green ? "green" : k < SIGNAL.green + SIGNAL.amber ? "amber" : "red";
}

/** A zebra crossing across the lane, east of a junction, and the stop line for each direction. */
export interface Crossing { i: number; street: string; x0: number; x1: number; stopEast: number; stopWest: number; poleEast: number; poleWest: number }

export function crossings(town: Town | null): Crossing[] {
  return (town?.streets ?? []).map((s, i) => ({
    i, street: s.name, x0: s.x + 4.35, x1: s.x + 10.55,
    stopEast: s.x + 3.7, stopWest: s.x + 11.3,
    poleEast: s.x + 3.95, poleWest: s.x + 11.55,
  }));
}

/** Is anybody on, or waiting at the edge of, this zebra crossing? */
export function peopleOn(c: Crossing, people: Pt[]): boolean {
  return people.some((q) => q.x >= c.x0 - 0.6 && q.x <= c.x1 + 0.6 && Math.abs(q.z) <= ROAD_HALF + 0.7);
}

/** The light a driver sees: red whenever somebody is on the crossing, whatever the timer says. */
export function signalFor(c: Crossing, t: number, people: Pt[]): Light {
  return peopleOn(c, people) ? "red" : lightAt(t, c.i);
}

/**
 * Would a vehicle whose nose goes from `fa` to `fb` along x cross this crossing's stop line against the signal?
 * Amber means stop, unless the vehicle is too close to the line to stop safely.
 */
export function runsRed(c: Crossing, light: Light, fa: number, fb: number): boolean {
  if (light === "green" || fa === fb) return false;
  const east = fb > fa, line = east ? c.stopEast : c.stopWest;
  const crosses = east ? fa < line && fb >= line : fa > line && fb <= line;
  if (!crosses) return false;
  return light === "red" || Math.abs(line - fa) > 3;
}

// ── other road users ─────────────────────────────────────────────────────────

/** A vehicle seen from above: its middle, and half its length and width. */
export interface Footprint { x: number; z: number; hl: number; hw: number }

/** How far a circle's middle is from a vehicle's outline (0 when inside it). */
export function gapToRect(p: Pt, o: Footprint): number {
  return Math.hypot(Math.max(Math.abs(p.x - o.x) - o.hl, 0), Math.max(Math.abs(p.z - o.z) - o.hw, 0));
}

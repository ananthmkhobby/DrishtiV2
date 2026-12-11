import * as THREE from "three";

/**
 * Posing the little people. A person (see person() in neighbourhood3d.ts) has two legs that bend at the hip and the knee and two arms
 * that swing from the shoulder, all found by name. Walking, sitting, gripping handlebars and pedalling are blends of those angles.
 */

export const smooth = (u: number): number => { const k = Math.min(1, Math.max(0, u)); return k * k * (3 - 2 * k); };
export const lerp = (a: number, b: number, k: number): number => a + (b - a) * k;
/** Turn from angle a to angle b the short way. */
export const lerpAngle = (a: number, b: number, k: number): number => a + Math.atan2(Math.sin(b - a), Math.cos(b - a)) * k;

export interface Pose {
  /** walking: the phase of the stride in radians, and how big the steps are (0 stands still) */
  walk?: number; amp?: number;
  /** 0 standing .. 1 sitting with the thighs level and the shins hanging */
  sit?: number;
  /** 0 arms at the sides .. 1 both hands out in front on handlebars */
  hands?: number;
  /** 0 .. 1: hands resting in the lap */
  lap?: number;
  /** pedalling: the crank angle in radians. Undefined means not on a cycle. */
  pedal?: number;
}

interface Rig { legL: THREE.Object3D; legR: THREE.Object3D; shinL: THREE.Object3D; shinR: THREE.Object3D; armL: THREE.Object3D; armR: THREE.Object3D }

function rigOf(p: THREE.Object3D): Rig | null {
  const c = p.userData.rig as Rig | null | undefined;
  if (c !== undefined) return c;
  const get = (n: string) => p.getObjectByName(n);
  const [legL, legR, shinL, shinR, armL, armR] = ["legL", "legR", "shinL", "shinR", "armL", "armR"].map(get);
  const r = legL && legR && shinL && shinR && armL && armR ? { legL, legR, shinL, shinR, armL, armR } : null;
  p.userData.rig = r;
  return r;
}

/** Set a person's limbs for this frame. Every angle is rebuilt from scratch, so poses never pile up. */
export function pose(p: THREE.Object3D, o: Pose): void {
  const r = rigOf(p);
  if (!r) return;
  const ph = o.walk ?? 0, amp = o.amp ?? 0, sit = o.sit ?? 0;
  let tl = Math.sin(ph) * amp, tr = -tl;                                              // thighs
  let sl = Math.max(0, -Math.cos(ph)) * amp * 0.9, sr = Math.max(0, Math.cos(ph)) * amp * 0.9; // shins bend on the back-swing
  let al = -Math.sin(ph) * amp * 0.9, ar = -al;                                       // arms swing against the legs
  if (o.pedal !== undefined) {
    const s = Math.sin(o.pedal), c = Math.cos(o.pedal);
    tl = -0.8 + s * 0.45; tr = -0.8 - s * 0.45; sl = 0.95 - c * 0.5; sr = 0.95 + c * 0.5;
  }
  tl = lerp(tl, -1.5, sit); tr = lerp(tr, -1.5, sit); sl = lerp(sl, 1.5, sit); sr = lerp(sr, 1.5, sit);
  const h = o.hands ?? 0, lap = o.lap ?? 0;
  al = lerp(lerp(al, -1.3, h), -0.75, lap); ar = lerp(lerp(ar, -1.3, h), -0.75, lap);
  r.legL.rotation.x = tl; r.legR.rotation.x = tr; r.shinL.rotation.x = sl; r.shinR.rotation.x = sr;
  r.armL.rotation.x = al; r.armR.rotation.x = ar;
}

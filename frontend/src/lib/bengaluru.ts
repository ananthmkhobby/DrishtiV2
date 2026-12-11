import * as THREE from "three";
import { box, canvasTex, mat } from "./three-kit";
import { runsRed, type Crossing, type Light } from "./roadrules";
import type { Pt, TownBridge } from "./route";

/**
 * The Bengaluru set for the street: made-up, low-poly, and drawn from things a child there really sees. Nothing here is a real
 * person, a real shop or anyone's brand. Auto-rickshaws and BMTC-style buses share the road and GIVE WAY to the child (they stop
 * when the child is in front of them); the metro runs on the viaduct; jacaranda and gulmohar trees line the pavement.
 */

/** A shop board in Kannada and English. The Kannada line uses whichever Kannada font the device has. */
export function knSignTex(kn: string, en: string, bg = "#f6c84a", fg = "#3a2412"): THREE.CanvasTexture {
  return canvasTex(512, 160, (g) => {
    g.fillStyle = bg; g.fillRect(0, 0, 512, 160);
    g.strokeStyle = "#7a3a12"; g.lineWidth = 10; g.strokeRect(5, 5, 502, 150);
    g.fillStyle = fg; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = '700 58px "Noto Sans Kannada","Kannada Sangam MN","Nirmala UI",Tunga,system-ui,sans-serif';
    g.fillText(kn, 256, 62, 470);
    g.font = "600 34px system-ui, sans-serif";
    g.fillText(en, 256, 122, 470);
  });
}

// ── trees ────────────────────────────────────────────────────────────────────
function bloomTree(x: number, z: number, s: number, tones: [number, number, number], petal: number): THREE.Group {
  const g = new THREE.Group();
  const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.24 * s, 0.34 * s, 2.4 * s, 6), mat(0x7a5238)); trunk.position.y = 1.2 * s; g.add(trunk);
  for (const [dx, dy, dz, r, c] of [[0, 3.4 * s, 0, 1.9 * s, tones[0]], [1.1 * s, 2.9 * s, 0.5 * s, 1.35 * s, tones[1]], [-1 * s, 3.0 * s, -0.4 * s, 1.5 * s, tones[2]], [0.1 * s, 4.3 * s, -0.2 * s, 1.2 * s, tones[1]]] as const) {
    const b = new THREE.Mesh(new THREE.IcosahedronGeometry(r, 1), mat(c)); b.position.set(dx, dy, dz); g.add(b);
  }
  const fall = new THREE.Mesh(new THREE.CircleGeometry(2.6 * s, 14), new THREE.MeshBasicMaterial({ color: petal, transparent: true, opacity: 0.55 }));
  fall.rotation.x = -Math.PI / 2; fall.position.y = 0.03; g.add(fall); // the fallen flowers under it
  g.position.set(x, 0, z);
  return g;
}
/** Purple jacaranda in bloom: the spring avenues. */
export const jacaranda = (x: number, z: number, s = 1) => bloomTree(x, z, s, [0x9a73d6, 0xb391e6, 0x8560c4], 0xb391e6);
/** Red-orange gulmohar. */
export const gulmohar = (x: number, z: number, s = 1) => bloomTree(x, z, s, [0xe2492f, 0xf06a36, 0xcf3a2b], 0xe2492f);

// ── things that roll ─────────────────────────────────────────────────────────
function wheel(r: number, w: number, x: number, y: number, z: number): THREE.Group {
  const g = new THREE.Group();
  const tyre = new THREE.Mesh(new THREE.CylinderGeometry(r, r, w, 14), mat(0x1c1c20));
  const hub = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.5, r * 0.5, w * 1.12, 10), mat(0xbfc0c8));
  g.add(tyre, hub);
  g.rotation.x = Math.PI / 2; g.position.set(x, y, z);
  return g;
}

/** A side profile (x along the vehicle, y up) pushed out sideways to `depth` and centred on z = 0. */
function extrudeSide(shape: THREE.Shape, depth: number, color: number): THREE.Mesh {
  const geo = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 6 });
  geo.translate(0, 0, -depth / 2);
  return new THREE.Mesh(geo, mat(color));
}

const plateTex = (text: string) => canvasTex(256, 96, (g) => {
  g.fillStyle = "#f2c316"; g.fillRect(0, 0, 256, 96);
  g.strokeStyle = "#1a1a1a"; g.lineWidth = 7; g.strokeRect(4, 4, 248, 88);
  g.fillStyle = "#1a1a1a"; g.textAlign = "center"; g.textBaseline = "middle";
  g.font = "700 46px system-ui, sans-serif"; g.fillText(text, 128, 52, 230);
});
const sloganTex = () => canvasTex(512, 110, (g) => {
  g.fillStyle = "#2a7f46"; g.fillRect(0, 0, 512, 110);
  g.fillStyle = "#ffd84a"; g.textAlign = "center"; g.textBaseline = "middle";
  g.font = '700 62px "Noto Sans Kannada","Kannada Sangam MN","Nirmala UI",Tunga,system-ui,sans-serif';
  g.fillText("ಶುಭ ಪ್ರಯಾಣ", 256, 58, 480);
});
const flat = (w: number, h: number, tex: THREE.Texture, x: number, y: number, z: number, faceY: number) => {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: tex }));
  m.position.set(x, y, z); m.rotation.y = faceY;
  return m;
};

/**
 * An auto-rickshaw: green body, yellow canvas hood, one front wheel under a curved nose, handlebars, a driver in khaki and a rear
 * bench behind a Kannada "happy journey" board. Faces +x; about 3.2 long. The child rides in the back, so the tub stays low and open.
 */
export function autoRickshaw(): THREE.Group {
  const g = new THREE.Group();
  const green = 0x2f8f4e, yellow = 0xf2c316, dark = 0x23232b;
  // the passenger tub at the back: rounded at the rear, wheels outside it
  const tub = new THREE.Shape();
  tub.moveTo(-1.45, 0.42); tub.lineTo(0.55, 0.42); tub.lineTo(0.55, 1.0); tub.lineTo(-1.2, 1.0); tub.quadraticCurveTo(-1.47, 1.0, -1.47, 0.72); tub.closePath();
  g.add(extrudeSide(tub, 1.3, green));
  // the front pod: a sloping nose over the single front wheel, narrower than the tub
  const nose = new THREE.Shape();
  nose.moveTo(0.3, 0.42); nose.lineTo(1.25, 0.42); nose.quadraticCurveTo(1.66, 0.42, 1.64, 0.8); nose.quadraticCurveTo(1.58, 1.08, 1.2, 1.12); nose.lineTo(0.55, 1.12); nose.lineTo(0.3, 1.0); nose.closePath();
  g.add(extrudeSide(nose, 0.92, green));
  g.add(box(0.1, 0.34, 1.34, dark, -1.47, 0.46, 0)); // rear bumper
  // windscreen: two thin pillars, a top rail and a tilted pane
  for (const z of [-0.43, 0.43]) g.add(box(0.06, 0.74, 0.06, dark, 0.55, 1.12, z));
  g.add(box(0.08, 0.06, 0.95, dark, 0.55, 1.84, 0));
  const pane = new THREE.Mesh(new THREE.PlaneGeometry(0.8, 0.72), new THREE.MeshBasicMaterial({ color: 0xbfe3f2, transparent: true, opacity: 0.5, side: THREE.DoubleSide }));
  pane.position.set(0.6, 1.48, 0); pane.rotation.set(0, Math.PI / 2, 0); g.add(pane);
  g.add(box(0.02, 0.03, 0.42, dark, 0.64, 1.2, 0.12)); // a wiper
  // rear pillars, a seat back and the driver's seat
  for (const z of [-0.64, 0.64]) g.add(box(0.07, 0.78, 0.07, dark, -1.3, 1.0, z));
  g.add(box(0.14, 0.5, 1.12, dark, -1.34, 1.0, 0));
  g.add(box(0.4, 0.14, 0.62, dark, 0.2, 1.0, 0));
  // the canvas hood: a curved sheet reaching over the windscreen and past the back
  const hood = new THREE.Shape();
  hood.moveTo(0.72, 1.86); hood.quadraticCurveTo(0.05, 2.14, -0.8, 2.08); hood.quadraticCurveTo(-1.5, 2.03, -1.68, 1.68);
  hood.lineTo(-1.6, 1.64); hood.quadraticCurveTo(-1.42, 1.96, -0.8, 2.0); hood.quadraticCurveTo(0.0, 2.05, 0.64, 1.8); hood.closePath();
  g.add(extrudeSide(hood, 1.52, yellow));
  // handlebar, headlamp, mirrors
  g.add(box(0.06, 0.2, 0.06, dark, 0.98, 1.12, 0), box(0.1, 0.06, 0.78, dark, 0.98, 1.3, 0));
  for (const z of [-0.4, 0.4]) { g.add(box(0.1, 0.1, 0.1, 0x777a82, 0.98, 1.27, z)); g.add(box(0.04, 0.2, 0.04, dark, 0.7, 1.84, z * 1.4), box(0.04, 0.14, 0.1, 0x9aa3ad, 0.7, 1.95, z * 1.4)); }
  const lamp = new THREE.Mesh(new THREE.SphereGeometry(0.15, 10, 8), new THREE.MeshBasicMaterial({ color: 0xfff1a8 })); lamp.position.set(1.62, 0.82, 0); g.add(lamp);
  g.add(box(0.06, 0.1, 0.1, 0xf08a1c, 1.5, 0.6, 0.38), box(0.06, 0.1, 0.1, 0xf08a1c, 1.5, 0.6, -0.38));
  // the back: a plate, the board and red lights
  g.add(flat(0.46, 0.17, plateTex("KA 00 · 0000"), -1.53, 0.55, 0, -Math.PI / 2));
  g.add(flat(1.06, 0.22, sloganTex(), -1.5, 0.82, 0, -Math.PI / 2));
  for (const z of [-0.5, 0.5]) g.add(box(0.05, 0.12, 0.14, 0xd8262a, -1.5, 0.5, z));
  // wheels: two behind, one in front
  g.add(wheel(0.32, 0.2, 1.28, 0.32, 0), wheel(0.34, 0.22, -0.85, 0.34, 0.74), wheel(0.34, 0.22, -0.85, 0.34, -0.74));
  // the driver, in khaki, with his hands on the bars
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.2, 0.4, 3, 8), mat(0x9a9566)); body.position.set(0.22, 1.42, 0); body.rotation.z = -0.12; g.add(body);
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.18, 10, 8), mat(0xb97d58)); head.position.set(0.28, 1.95, 0); g.add(head);
  const hair = new THREE.Mesh(new THREE.SphereGeometry(0.19, 10, 6, 0, Math.PI * 2, 0, Math.PI / 2), mat(0x1d1a18)); hair.position.set(0.27, 1.98, 0); g.add(hair);
  for (const z of [-0.26, 0.26]) { const arm = box(0.55, 0.09, 0.09, 0x9a9566, 0.66, 1.34, z * 0.9); arm.rotation.z = -0.1; g.add(arm); }
  g.scale.setScalar(1.45);
  return g;
}

/** A city bus in blue and white with a destination board. Faces +x; 10 long. */
export function cityBus(kn = "ಮೆಜೆಸ್ಟಿಕ್", en = "Majestic"): THREE.Group {
  const g = new THREE.Group();
  g.add(box(10, 2.5, 2.8, 0x2a5fb0, 0, 0.55, 0), box(10.04, 0.45, 2.84, 0xf4f0e8, 0, 1.15, 0), box(9.2, 0.9, 2.86, 0x28384a, -0.1, 1.85, 0), box(10, 0.14, 2.8, 0xf4f0e8, 0, 3.05, 0));
  const board = (w: number, h: number) => new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: knSignTex(kn, en, "#101820", "#ffd24a") }));
  const front = board(2.2, 0.7); front.rotation.y = Math.PI / 2; front.position.set(5.03, 2.75, 0); g.add(front);
  for (const s of [1, -1]) { const side = board(2.8, 0.88); side.position.set(2.9, 2.75, s * 1.43); if (s < 0) side.rotation.y = Math.PI; g.add(side); }
  const stripe = box(10.05, 0.12, 2.86, 0xf6c63a, 0, 0.55, 0); g.add(stripe);
  for (const x of [-3.3, 3.2]) for (const z of [-1.4, 1.4]) g.add(wheel(0.58, 0.3, x, 0.58, z));
  return g;
}

// ── the metro ────────────────────────────────────────────────────────────────
const CAR_LEN = 11, CAR_W = 3.4, CAR_H = 3.28, NOSE = 1.6, BODY_Y = 0.5;
const carSection = (): THREE.Shape => {
  const h = CAR_W / 2, s = new THREE.Shape();
  s.moveTo(-h, 0); s.lineTo(h, 0); s.lineTo(h, 2.45); s.quadraticCurveTo(h, CAR_H - 0.08, 0.95, CAR_H); s.lineTo(-0.95, CAR_H); s.quadraticCurveTo(-h, CAR_H - 0.08, -h, 2.45); s.closePath();
  return s;
};
const ledTex = (text: string) => canvasTex(256, 48, (g) => {
  g.fillStyle = "#0b0b10"; g.fillRect(0, 0, 256, 48);
  g.fillStyle = "#ffb43a"; g.textAlign = "center"; g.textBaseline = "middle"; g.font = "700 30px system-ui, sans-serif";
  g.fillText(text, 128, 26, 240);
});

/** The end of a train: the car's own section, narrowed and lowered towards the tip. Built pointing along +z and turned by the caller. */
function trainNose(): THREE.Mesh {
  const geo = new THREE.ExtrudeGeometry(carSection(), { depth: NOSE, bevelEnabled: false, curveSegments: 5 });
  const p = geo.attributes.position;
  for (let i = 0; i < p.count; i++) {
    const t = p.getZ(i) / NOSE;
    p.setX(i, p.getX(i) * (1 - 0.38 * t)); p.setY(i, p.getY(i) * (1 - 0.12 * t));
  }
  geo.computeVertexNormals();
  return new THREE.Mesh(geo, mat(0xf3f0f8));
}

/** A sliding door on one side of a coach: two leaves that part along the wall. */
export interface Door { a: THREE.Object3D; b: THREE.Object3D; side: 1 | -1; x: number; ax: number; bx: number }
const DOOR_TRAVEL = 0.74;

/** Where things are inside a coach, from its middle: the floor, the seat tops. */
export const FLOOR_Y = BODY_Y + 0.12, BENCH_TOP = BODY_Y + 0.57;

/**
 * One metro coach: a rounded white body with a purple band, a window row and sliding doors on both sides, air-conditioning pods on the
 * roof, a dark under-frame and two bogies on the rails. Inside are a floor, benches along both walls, poles and a hand rail, which show when
 * the outside is made see-through (see setGhost). `cab` puts a driver's end on the front (+1), the back (-1) or both (2).
 * Faces +x; the rails are at y = 0.
 */
export function metroCoach(cab: 0 | 1 | -1 | 2 = 0): THREE.Group {
  const g = new THREE.Group(), top = new THREE.Group(), doors: Door[] = [];
  top.position.y = BODY_Y; g.add(top);
  g.userData.shell = top; g.userData.doors = doors;
  const body = new THREE.Mesh(new THREE.ExtrudeGeometry(carSection(), { depth: CAR_LEN, bevelEnabled: false, curveSegments: 5 }), mat(0xf3f0f8));
  body.geometry.translate(0, 0, -CAR_LEN / 2); body.rotation.y = Math.PI / 2; top.add(body);
  const glass = 0x27333f, skin = 0xe3deee, purple = 0x7b3fa0;
  for (const s of [1, -1] as const) {
    const z = s * (CAR_W / 2);
    const on = (w: number, h: number, c: number, x: number, y: number, out: number) => box(w, h, 0.03, c, x, y, z + s * out);
    top.add(on(CAR_LEN - 0.1, 0.55, purple, 0, 0.55, 0.012), on(CAR_LEN - 0.1, 0.1, 0xb58ad6, 0, 1.1, 0.012), on(CAR_LEN - 0.1, 0.5, 0x45434f, 0, 0, 0.012));
    for (const x of [-4.85, -1.65, 0, 1.65, 4.85]) top.add(on(x === 0 ? 1.4 : x === 4.85 || x === -4.85 ? 1.0 : 1.5, 1.05, glass, x, 1.3, 0.014));
    for (const x of [-3.3, 3.3]) { // a sliding door: a dark doorway, and two leaves that part to show it
      top.add(on(1.5, 2.0, 0x1c1a24, x, 0.42, 0.018));
      const leaf = (cx: number) => {
        const l = new THREE.Group(); l.position.set(cx, 0, 0);
        l.add(box(0.74, 2.0, 0.03, skin, 0, 0.42, z + s * 0.026), box(0.5, 1.0, 0.03, glass, 0, 1.3, z + s * 0.04), box(0.03, 2.0, 0.03, 0x55505f, s > 0 ? 0.37 : -0.37, 0.42, z + s * 0.045));
        return l;
      };
      const a = leaf(x - 0.375), b = leaf(x + 0.375);
      top.add(a, b);
      doors.push({ a, b, side: s, x, ax: x - 0.375, bx: x + 0.375 });
    }
  }
  for (const x of [-2.6, 2.6]) top.add(box(2.4, 0.3, 1.7, 0x8a8795, x, CAR_H, 0));
  // inside: floor, a bench along each wall between the doors, poles and a hand rail
  g.add(box(CAR_LEN - 0.4, 0.12, CAR_W - 0.3, 0x8a8497, 0, BODY_Y, 0));
  for (const s of [1, -1]) for (const [cx, len] of [[0, 4.4], [-4.85, 1.0], [4.85, 1.0]] as const) {
    g.add(box(len, 0.4, 0.5, 0x3d2a4a, cx, FLOOR_Y, s * 1.15), box(len, 0.12, 0.56, 0x7b4fa3, cx, FLOOR_Y + 0.4, s * 1.15), box(len, 0.5, 0.1, 0x7b4fa3, cx, BENCH_TOP, s * 1.5));
  }
  for (const x of [-1.4, 1.4]) { const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.04, 0.04, 2.5, 6), mat(0xd7d7e0)); pole.position.set(x, FLOOR_Y + 1.25, 0); g.add(pole); }
  g.add(box(9.2, 0.05, 0.05, 0xd7d7e0, 0, FLOOR_Y + 2.4, 0));
  g.add(box(9.8, 0.26, 2.5, 0x3a3947, 0, 0.3, 0));
  for (const bx of [-3.6, 3.6]) {
    g.add(box(2.6, 0.2, 1.9, 0x2f2e3a, bx, 0.12, 0));
    for (const dx of [-0.9, 0.9]) for (const dz of [-0.8, 0.8]) g.add(wheel(0.3, 0.16, bx + dx, 0.3, dz));
  }
  for (const end of cab === 2 ? [1, -1] : cab === 0 ? [] : [cab]) {
    const nose = trainNose(); nose.rotation.y = end * Math.PI / 2; nose.position.set(end * (CAR_LEN / 2), 0, 0); top.add(nose);
    const tip = CAR_LEN / 2 + NOSE + 0.012, W = CAR_W * 0.62, face = end * Math.PI / 2;
    const frontBox = (w: number, h: number, c: number, y: number, z: number, basic = false) => {
      const m = new THREE.Mesh(new THREE.BoxGeometry(0.04, h, w), basic ? new THREE.MeshBasicMaterial({ color: c }) : mat(c));
      m.position.set(end * tip, y + h / 2, z); top.add(m);
    };
    frontBox(W * 0.82, 0.5, purple, 0.5, 0);             // the purple band across the front
    frontBox(W * 0.8, 0.98, glass, 1.5, 0);              // the driver's windscreen
    frontBox(W * 0.22, 0.1, 0xfff4d0, 0.75, W * 0.36, true); frontBox(W * 0.22, 0.1, 0xfff4d0, 0.75, -W * 0.36, true); // headlamps
    const sign = new THREE.Mesh(new THREE.PlaneGeometry(W * 0.62, 0.24), new THREE.MeshBasicMaterial({ map: ledTex("NAMMA METRO") }));
    sign.rotation.y = face; sign.position.set(end * (tip + 0.03), 2.62, 0); top.add(sign);
    frontBox(0.3, 0.28, 0x2f2e3a, -0.18, 0);             // the coupler
  }
  return g;
}

/** Cars joined into one train, with a driver's end on each side so it can run either way. Faces +x; centred on x = 0. */
export function metroTrain(cars: number): THREE.Group {
  const t = new THREE.Group(), doors: (Door & { car: THREE.Object3D })[] = [];
  for (let i = 0; i < cars; i++) {
    const c = metroCoach(cars === 1 ? 2 : i === 0 ? -1 : i === cars - 1 ? 1 : 0);
    c.position.x = (i - (cars - 1) / 2) * (CAR_LEN + 0.4);
    t.add(c);
    for (const d of c.userData.doors as Door[]) doors.push({ ...d, car: c });
    if (i < cars - 1) t.add(box(0.5, 2.7, 2.9, 0x3b3a45, c.position.x + CAR_LEN / 2 + 0.2 - 0.05, BODY_Y + 0.3, 0)); // the rubber join between cars
  }
  t.userData.doors = doors;
  return t;
}

/** Open (k = 1) or close (k = 0) every door on one side of a train. `side` is in the train's own terms: +1 is its +z side. */
export function setDoors(train: THREE.Object3D, side: 1 | -1, k: number): void {
  for (const d of train.userData.doors as (Door & { car: THREE.Object3D })[]) {
    if (d.side !== side) continue;
    d.a.position.x = d.ax - DOOR_TRAVEL * k; d.b.position.x = d.bx + DOOR_TRAVEL * k;
  }
}

/** Make the outside of a train see-through (k = 1), so the benches and the people on them show; k = 0 puts it back to solid. */
export function setGhost(train: THREE.Object3D, k: number): void {
  for (const c of train.children) {
    const shell = c.userData.shell as THREE.Object3D | undefined;
    if (!shell) continue;
    shell.traverse((o) => {
      const m = (o as THREE.Mesh).material as THREE.Material | THREE.Material[] | undefined;
      for (const x of Array.isArray(m) ? m : m ? [m] : []) {
        const on = k > 0.001;
        if (x.transparent !== on) { x.transparent = on; x.needsUpdate = true; } // the shader has an opaque variant: switching needs a rebuild
        x.opacity = 1 - k * 0.8; x.depthWrite = k < 0.02;
      }
    });
  }
}

/**
 * An elevated platform beside the track at a station, level with the train's floor, with a yellow safety line, a stair head at one end
 * and boards at both. It is built at the origin of the track's z and faces the road (the platform is on the +z side of the train).
 */
export function metroPlatform(x: number, y: number, z: number, kn: string, en: string): THREE.Group {
  const g = new THREE.Group(), top = y + BODY_Y + 0.12;
  const zc = z + CAR_W / 2 + 1.6;
  g.add(box(19, top - y, 2.9, 0xd9d2e2, 0, y, zc), box(19.1, 0.12, 0.28, 0xf4c430, 0, top - 0.04, z + CAR_W / 2 + 0.2), box(19, 0.3, 0.5, 0x7b3fa0, 0, y - 0.3, zc + 1.1));
  const board = (px: number) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(4.4, 1.35), new THREE.MeshBasicMaterial({ map: knSignTex(kn, en, "#5b2a86", "#ffffff") }));
    m.position.set(px, top + 4.6, zc + 1.38); g.add(box(0.12, 3.95, 0.12, 0x7b3fa0, px - 2, top, zc + 1.35), box(0.12, 3.95, 0.12, 0x7b3fa0, px + 2, top, zc + 1.35), m); // hung high: the camera looks over it at the child
  };
  board(-7.2); // clear of the door, the seat and the stair head, so the camera never has a board between it and the child
  g.add(box(1.8, 2.5, 2.4, 0x7b3fa0, 8.4, top, zc), box(0.9, 2.0, 0.06, 0x1c1a24, 8.4, top, zc + 1.23)); // the stair head
  g.position.set(x, 0, 0);
  return g;
}
/** A vehicle on the road. half and hw are half its length and half its width, for keeping a safe distance. */
export interface Rider { obj: THREE.Object3D; dir: number; speed: number; z: number; slow: boolean; wrap: [number, number]; half: number; hw: number }

export interface BengaluruSet { group: THREE.Group; riders: Rider[]; metro: THREE.Group }

/** Vehicles on the road and a train on the viaduct. `moving` is false for reduced motion: they stand where they are. */
export function buildTraffic(len: number, moving: boolean): BengaluruSet {
  const group = new THREE.Group(), riders: Rider[] = [];
  const lo = -24, hi = len + 24;
  // India drives on the left: travelling +x keeps to -z (the far lane), travelling -x to +z. A bus is wider, so its lane is a little further out.
  const add = (obj: THREE.Group, dir: number, x: number, speed: number, half: number, hw: number, face = true) => {
    const z = (dir > 0 ? -1 : 1) * (hw > 1.2 ? 2.45 : 2.3);
    obj.position.set(x, 0, z);
    if (dir < 0 && face) obj.rotation.y = Math.PI;
    group.add(obj);
    riders.push({ obj, dir, speed: moving ? speed : 0, z, slow: false, wrap: [lo, hi], half, hw });
  };
  const autos = [[1, 30, 6.5], [-1, 70, 7], [1, 118, 6], [-1, 150, 7.5], [1, 205, 6.8], [-1, 250, 6.2], [1, 280, 7]] as const;
  for (const [d, x, sp] of autos) add(autoRickshaw(), d, x, sp, 2.4, 1.0);
  for (const [d, x, sp] of [[-1, 100, 5.2], [1, 232, 5]] as const) add(cityBus(), d, x, sp, 5.1, 1.5);
  const metro = metroTrain(3);
  metro.position.set(60, 16.4, -52);
  metro.userData.run = moving;
  group.add(metro);
  return { group, riders, metro };
}

/** What the traffic must obey: the zebra crossings and their signals, and the people who might be on them. */
export interface TrafficRules { crossings: Crossing[]; people: Pt[]; light: (c: Crossing) => Light }

/**
 * Move the traffic. A vehicle waits for: a person or the child in its lane just ahead, the vehicle in front of it (nobody drives through
 * anybody), and a red or amber signal at a crossing. Then it goes on.
 */
export function stepTraffic(set: BengaluruSet, dt: number, child: { x: number; z: number }, t: number, rules?: TrafficRules): void {
  for (const r of set.riders) {
    if (r.speed === 0) continue;
    const x = r.obj.position.x;
    const blocks = (q: Pt) => { const ahead = (q.x - x) * r.dir; return ahead > -1 && ahead < r.half + 5.5 && Math.abs(q.z - r.z) < r.hw + 1.5; };
    let slow = blocks(child) || !!rules?.people.some(blocks);
    if (!slow) for (const o of set.riders) { // keep a gap behind the vehicle in front, in the same lane
      if (o === r || o.dir !== r.dir || Math.abs(o.z - r.z) > 0.5) continue;
      const gap = (o.obj.position.x - x) * r.dir - r.half - o.half;
      if (gap > -1 && gap < 2.5) { slow = true; break; }
    }
    if (!slow && rules) { // stop at the line for a red light, or for people on the zebra
      const fa = x + r.dir * r.half, fb = fa + r.dir * r.speed * dt * 1.5;
      slow = rules.crossings.some((c) => runsRed(c, rules.light(c), fa, fb));
    }
    r.slow = slow;
    if (!slow) r.obj.position.x += r.dir * r.speed * dt;
    r.obj.position.y = Math.sin(t * 14 + r.z * 3) * 0.015;
    const to = r.obj.position.x > r.wrap[1] ? r.wrap[0] : r.obj.position.x < r.wrap[0] ? r.wrap[1] : null;
    // back to the other end of the road, but only when nobody is there: a vehicle never appears on top of another
    if (to !== null && !set.riders.some((o) => o !== r && o.dir === r.dir && Math.abs(o.z - r.z) < 0.5 && Math.abs(o.obj.position.x - to) < r.half + o.half + 3)) r.obj.position.x = to;
  }
  if (set.metro.userData.run === true) {
    set.metro.position.x += 9 * dt;
    if (set.metro.position.x > 360) set.metro.position.x = -70;
  }
}


/**
 * A bicycle the child can ride: red frame, spoked wheels, a saddle, handlebars, and a crank with pedals. Faces +x and is built to the
 * child's size (the child's hips sit on the saddle, 0.38 behind the bike's middle). The wheels and crank turn: see Bike.
 */
export interface Bike { wheels: THREE.Object3D[]; crank: THREE.Object3D }
export function bicycle(): THREE.Group {
  const g = new THREE.Group();
  const frame = 0xd2442b, dark = 0x2a2a2a;
  const wheels: THREE.Object3D[] = [];
  for (const x of [-0.62, 0.62]) {
    const w = new THREE.Group(); w.position.set(x, 0.57, 0);
    w.add(new THREE.Mesh(new THREE.TorusGeometry(0.5, 0.07, 6, 18), mat(0x1c1c20)));
    for (let i = 0; i < 3; i++) { const sp = new THREE.Mesh(new THREE.BoxGeometry(0.96, 0.03, 0.03), mat(0xc9c9d0)); sp.rotation.z = (i * Math.PI) / 3; w.add(sp); }
    g.add(w); wheels.push(w);
  }
  g.add(box(1.0, 0.08, 0.08, frame, 0.05, 0.84, 0), box(0.08, 0.42, 0.08, frame, -0.36, 0.5, 0), box(0.08, 1.0, 0.08, frame, 0.5, 0.52, 0));
  const down = box(0.9, 0.07, 0.07, frame, 0, 0, 0); down.position.set(0.08, 0.78, 0); down.rotation.z = -0.62; g.add(down);
  g.add(box(0.38, 0.09, 0.2, dark, -0.4, 0.88, 0), box(0.06, 0.2, 0.06, dark, -0.38, 0.7, 0)); // the saddle: its top is where the child's hips sit
  g.add(box(0.1, 0.1, 0.62, dark, 0.52, 1.5, 0), box(0.05, 0.55, 0.05, dark, 0.5, 1.0, 0));    // the handlebars
  const crank = new THREE.Group(); crank.position.set(0.0, 0.6, 0);
  for (const s of [-1, 1]) { crank.add(box(0.05, 0.2, 0.05, dark, 0, s > 0 ? 0 : -0.2, s * 0.12)); const pd = box(0.2, 0.05, 0.12, 0x555555, 0, s > 0 ? 0.2 : -0.2, s * 0.2); crank.add(pd); }
  g.add(crank);
  g.userData.bike = { wheels, crank } satisfies Bike;
  return g;
}

/** A metro station on the pavement: a purple canopy, a bilingual board and a flight of steps going up. */
export function metroStation(x: number, z: number): THREE.Group {
  const g = new THREE.Group();
  const purple = 0x7b3fa0;
  g.add(box(6.8, 0.06, 3.4, 0xcdbfe0, 0, 0, 0), box(0.45, 4.2, 0.45, purple, -3.0, 0, 1.4), box(0.45, 4.2, 0.45, purple, 3.0, 0, 1.4), box(6.9, 0.35, 3.4, purple, 0, 4.2, 0));
  for (let i = 0; i < 4; i++) g.add(box(4.6, 0.3, 0.7, 0xddd3c4, 0, i * 0.3, -1.3 + i * 0.0 - i * 0.28));
  g.add(box(0.12, 1.1, 0.7, 0x2c2a3a, -1.4, 0.06, 0.8), box(0.12, 1.1, 0.7, 0x2c2a3a, 1.4, 0.06, 0.8)); // the ticket gates
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(5.6, 1.7), new THREE.MeshBasicMaterial({ map: knSignTex("ನಮ್ಮ ಮೆಟ್ರೋ", "NAMMA METRO", "#5b2a86", "#ffffff") }));
  sign.position.set(0, 5.6, 1.72); g.add(sign, box(0.12, 1.2, 0.12, purple, -2.4, 4.4, 1.6), box(0.12, 1.2, 0.12, purple, 2.4, 4.4, 1.6));
  g.position.set(x, 0, z);
  return g;
}

// ── the lake bridge ───────────────────────────────────────────────────────────
const BRIDGE_RISE = 1.1, BRIDGE_RAMP = 10;

/** How high the deck is at world x: level with the street at both ends, rising smoothly to the crest in the middle. */
export function bridgeHeight(b: TownBridge, x: number): number {
  const d = Math.min(x - b.x0, b.x1 - x);
  if (d <= 0) return 0;
  const k = Math.min(1, d / BRIDGE_RAMP);
  return BRIDGE_RISE * k * k * (3 - 2 * k);
}

/**
 * A wooden footbridge over the lake between two streets: a gently arched deck, rails, stone piers standing in the water, lamps at the
 * crest and a bilingual board at each end. People walk it and an auto or a cycle may cross slowly. Built in world coordinates.
 */
export function lakeBridge(b: TownBridge): THREE.Group {
  const g = new THREE.Group();
  const wood = 0xb98a5c, rail = 0x8a5a33, stone = 0xcfc7b6, W = b.half * 2;
  const seg = 1, n = Math.ceil((b.x1 - b.x0) / seg);
  const plank = mat(wood), railM = mat(rail);
  for (let i = 0; i < n; i++) { // the deck, in short boards that follow the curve
    const xa = b.x0 + i * seg, xb = Math.min(b.x1, xa + seg), ya = bridgeHeight(b, xa), yb = bridgeHeight(b, xb), len = Math.hypot(xb - xa, yb - ya);
    const m = new THREE.Mesh(new THREE.BoxGeometry(len + 0.02, 0.24, W), plank);
    m.position.set((xa + xb) / 2, (ya + yb) / 2 - 0.12, b.z); m.rotation.z = Math.atan2(yb - ya, xb - xa); g.add(m);
    for (const s of [-1, 1]) { // the hand rail, on both sides, tilted with the board
      const r = new THREE.Mesh(new THREE.BoxGeometry(len + 0.02, 0.08, 0.1), railM);
      r.position.set((xa + xb) / 2, (ya + yb) / 2 + 0.95, b.z + s * (b.half - 0.08)); r.rotation.z = m.rotation.z; g.add(r);
      const r2 = new THREE.Mesh(new THREE.BoxGeometry(len + 0.02, 0.06, 0.08), railM);
      r2.position.set((xa + xb) / 2, (ya + yb) / 2 + 0.5, b.z + s * (b.half - 0.08)); r2.rotation.z = m.rotation.z; g.add(r2);
    }
  }
  for (let x = b.x0; x <= b.x1 + 0.01; x += 2.6) for (const s of [-1, 1]) { // posts
    const y = bridgeHeight(b, Math.min(x, b.x1));
    g.add(box(0.12, 1.0, 0.12, rail, Math.min(x, b.x1), y, b.z + s * (b.half - 0.08)));
  }
  for (let x = b.x0 + 8; x < b.x1 - 6; x += 8) for (const s of [-1, 1]) { // piers in the water
    const y = bridgeHeight(b, x);
    g.add(box(0.7, Math.max(0.3, y - 0.2), 0.7, stone, x, 0, b.z + s * (b.half - 0.6)), box(0.9, 0.18, 1.0, 0x9a948a, x, 0, b.z + s * (b.half - 0.6)));
  }
  const mid = (b.x0 + b.x1) / 2;
  for (const f of [0.3, 0.5, 0.7]) for (const s of [-1, 1]) { // lamps along the crest
    const x = b.x0 + (b.x1 - b.x0) * f, y = bridgeHeight(b, x);
    const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.2, 8, 6), new THREE.MeshBasicMaterial({ color: 0xffe9a0 }));
    bulb.position.set(x, y + 2.35, b.z + s * (b.half - 0.08));
    g.add(box(0.1, 1.35, 0.1, 0x3a3a44, x, y + 1.0, b.z + s * (b.half - 0.08)), bulb);
  }
  for (const [x, dx] of [[b.x0 + 4.2, 1], [b.x1 - 4.2, -1]] as const) { // the name, where the bridge starts and ends: facing the street and the lake
    const board = new THREE.Mesh(new THREE.PlaneGeometry(3.6, 1.12), new THREE.MeshBasicMaterial({ map: knSignTex(b.kn, b.name, "#2f6fb3", "#ffffff"), side: THREE.DoubleSide }));
    board.position.set(x, 3.55, b.z + b.half + 0.9);
    g.add(box(0.14, 3.0, 0.14, 0x4a3f55, x - 1.6 * dx, 0, b.z + b.half + 0.9), box(0.14, 3.0, 0.14, 0x4a3f55, x + 1.6 * dx, 0, b.z + b.half + 0.9), board);
  }
  void mid;
  return g;
}

// ── landmarks ────────────────────────────────────────────────────────────────
function prism(w: number, h: number, len: number, color: number, opacity = 1): THREE.Mesh {
  const shape = new THREE.Shape(); shape.moveTo(-w / 2, 0); shape.lineTo(w / 2, 0); shape.lineTo(0, h); shape.closePath();
  const geo = new THREE.ExtrudeGeometry(shape, { depth: len, bevelEnabled: false });
  geo.rotateY(Math.PI / 2); geo.translate(-len / 2, 0, 0);
  return new THREE.Mesh(geo, new THREE.MeshLambertMaterial({ color, transparent: opacity < 1, opacity }));
}

/** A glass house in a garden: an iron frame, glass walls, a long roof crossed by a taller one. A made-up building in the spirit of the city's park glasshouse. */
export function glassHouse(x: number, z: number): THREE.Group {
  const g = new THREE.Group();
  const glass = 0xbfe8ea;
  const wall = new THREE.Mesh(new THREE.BoxGeometry(26, 4.2, 9), new THREE.MeshLambertMaterial({ color: glass, transparent: true, opacity: 0.45 })); wall.position.y = 2.7; g.add(wall);
  g.add(box(27, 0.7, 10, 0xcfc4b0, 0, 0, 0));
  const nave = prism(10, 4.4, 26.6, glass, 0.5); nave.position.y = 4.8; g.add(nave);
  const wing = new THREE.Mesh(new THREE.BoxGeometry(9, 5.4, 15), new THREE.MeshLambertMaterial({ color: glass, transparent: true, opacity: 0.45 })); wing.position.y = 3.4; g.add(wing);
  const wingRoof = prism(10, 5, 9.4, glass, 0.5); wingRoof.rotation.y = Math.PI / 2; wingRoof.position.y = 6.1; g.add(wingRoof);
  for (let i = -6; i <= 6; i++) g.add(box(0.16, 4.5, 0.16, 0x2f3b44, i * 2.1, 0.7, 4.55), box(0.16, 4.5, 0.16, 0x2f3b44, i * 2.1, 0.7, -4.55));
  g.add(box(26.8, 0.2, 0.2, 0x2f3b44, 0, 5.0, 4.6), box(26.8, 0.2, 0.2, 0x2f3b44, 0, 5.0, -4.6));
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(6, 1.9), new THREE.MeshBasicMaterial({ map: knSignTex("ಗಾಜಿನ ಮನೆ", "Glass House", "#1f5a3c", "#fff6d8") }));
  sign.position.set(0, 7.4, 5.2); g.add(sign, box(0.14, 2.6, 0.14, 0x2f3b44, -2.8, 5.8, 5.1), box(0.14, 2.6, 0.14, 0x2f3b44, 2.8, 5.8, 5.1));
  g.position.set(x, 0, z);
  return g;
}

/** A big granite government hall with a dome, far behind the school: a skyline mark, nothing more. */
export function stateHall(x: number, z: number): THREE.Group {
  const g = new THREE.Group();
  const stone = 0xb9a596, light = 0xd4c3b4;
  g.add(box(46, 6, 12, stone, 0, 0, 0), box(34, 5, 9, light, 0, 6, 0), box(12, 3, 10, stone, 0, 11, 0));
  for (let i = 0; i < 8; i++) g.add(new THREE.Mesh(new THREE.CylinderGeometry(0.55, 0.6, 7, 8), mat(0xe6dccf)).translateX(-6.3 + i * 1.8).translateY(3.5).translateZ(7.2));
  g.add(box(15, 0.7, 2.4, light, 0, 7, 7.2), prism(15, 3, 2.4, stone).translateY(7.7).translateZ(7.2).rotateY(Math.PI / 2));
  const drum = new THREE.Mesh(new THREE.CylinderGeometry(3.6, 3.8, 3, 16), mat(light)); drum.position.y = 15.5; g.add(drum);
  const dome = new THREE.Mesh(new THREE.SphereGeometry(3.7, 16, 10, 0, Math.PI * 2, 0, Math.PI / 2), mat(0x9a8b7d)); dome.position.y = 17; g.add(dome);
  g.add(box(0.2, 5, 0.2, 0xcccccc, 0, 20.4, 0));
  for (const sx of [-17, 17]) { const d = new THREE.Mesh(new THREE.SphereGeometry(2.2, 12, 8, 0, Math.PI * 2, 0, Math.PI / 2), mat(0x9a8b7d)); d.position.set(sx, 11, 0); g.add(box(4, 1.5, 4, light, sx, 11, 0), d.translateY(1.4)); }
  g.add(box(1.8, 0.9, 0.05, 0xf6c63a, 1.0, 24.0, 0), box(1.8, 0.9, 0.05, 0xd2312b, 1.0, 23.1, 0));
  g.position.set(x, 0, z);
  g.scale.setScalar(1.6);
  return g;
}

/** A tender-coconut cart: a pile of green coconuts on a wooden cart with two wheels. About 2.4 wide. */
export function coconutCart(x: number, z: number): THREE.Group {
  const g = new THREE.Group();
  g.add(box(2.4, 0.7, 1.3, 0x9a6a3e, 0, 0.35, 0));
  for (let i = 0; i < 9; i++) { const c = new THREE.Mesh(new THREE.SphereGeometry(0.32, 8, 6), mat(i % 3 ? 0x6bb34f : 0x8cc860)); c.position.set(-0.8 + (i % 3) * 0.8, 1.25 + (i > 5 ? 0.45 : 0), -0.3 + Math.floor(i / 3) * 0.3); g.add(c); }
  g.add(wheel(0.45, 0.14, -1.0, 0.45, 0.75), wheel(0.45, 0.14, -1.0, 0.45, -0.75));
  g.position.set(x, 0, z);
  return g;
}

/** A flower seller's mat with heaps of marigold and jasmine. */
export function flowerMat(x: number, z: number): THREE.Group {
  const g = new THREE.Group();
  g.add(box(2.6, 0.08, 1.6, 0xd9a35b, 0, 0, 0));
  [[0xf29a1f, -0.8, 0.3], [0xf7c92a, 0, -0.2], [0xfdfdf0, 0.8, 0.3], [0xe94f8a, 0.1, 0.45]].forEach(([c, dx, dz]) => {
    const heap = new THREE.Mesh(new THREE.SphereGeometry(0.42, 8, 6, 0, Math.PI * 2, 0, Math.PI / 2), mat(c as number)); heap.position.set(dx as number, 0.08, dz as number); g.add(heap);
  });
  g.position.set(x, 0, z);
  return g;
}

/** Yellow and red flags (the state's colours) strung between two points, as the lane's festival look. */
export function flagString(x0: number, x1: number, y: number, z: number): THREE.Group {
  const g = new THREE.Group();
  const n = Math.max(2, Math.floor((x1 - x0) / 1.1));
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), sag = Math.sin(t * Math.PI) * 0.7;
    g.add(box(0.5, 0.6, 0.04, i % 2 ? 0xf6c63a : 0xd2312b, x0 + (x1 - x0) * t, y - sag - 0.6, z));
  }
  return g;
}

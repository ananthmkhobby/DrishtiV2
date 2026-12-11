import * as THREE from "three";
import { bridgeAt, nearestWalkable, planRoute, walkable, type Pt, type Town } from "./route";
import { lerp, lerpAngle, pose, smooth, type Pose } from "./rig";
import { BODY, ROAD_HALF, onBridge, crossings, driveTarget, gapToRect, inJunction, laneFor, nearestRoad, onRoad, peopleOn, runsRed, signalFor, type Crossing, type Light, type Wheels } from "./roadrules";
import { box, canvasTex, mat } from "./three-kit";
import { LANDMARKS } from "./landmarks";
import { FLOOR_Y, autoRickshaw, bicycle, bridgeHeight, lakeBridge, buildTraffic, coconutCart, metroPlatform, metroStation, metroTrain, setDoors, setGhost, type Bike, flagString, flowerMat, glassHouse, gulmohar, jacaranda, knSignTex, stateHall, stepTraffic, type BengaluruSet } from "./bengaluru";

/**
 * A small walkable 3D street, original to this app, set in Bengaluru. Low-poly, sunny, pastel shopfronts with striped awnings and
 * Kannada + English boards, water tanks on the roofs, poles and wires, jacaranda and gulmohar trees, auto-rickshaws and buses that give
 * way to the child, and a metro viaduct with a train far behind (see bengaluru.ts). Friends are INVENTED characters standing at their places along the street.
 *
 * The child walks with the arrow keys or WASD, an on-screen pad, or by tapping the street. They arrive INVISIBLE (a pale ghost
 * that the friends do not notice) and choose when to become visible.
 */

export interface WorldFriend { id: string; name: string; emoji: string; x: number; place: string; role: "senior" | "junior"; age: number; setting?: string | null }
/** Somewhere to go that is not a friend: the Market Day stall. */
export interface WorldPlace { id: string; name: string; emoji: string; x: number }
/** A real classmate who has chosen to be visible. The server sends only a made-up nickname and an avatar: never a name. */
/** One of the fixed signals a buddy can send (the server owns the list). */
export interface SignalInfo { code: string; emoji: string; label: string }
export interface RemotePlayer { id: string; nick: string; avatar: string; x: number; z: number; buddy?: boolean }
/** How the child gets about the street. Walking is the default; the metro is a ride between stations, not a mode. */
export type RideMode = "walk" | "cycle" | "auto";
export interface MetroStop { name: string; kn: string; x: number }
/** Shown while on the metro: where it is going. */
export interface RideInfo { to: string; kn: string; from?: string; arrived?: boolean }
/** What the child is doing right now while getting on or off a vehicle or riding the metro, in a few words (null when nothing special). */
const STAGE_TEXT: Record<Stage, string> = { enter: "Walking to the station", ascend: "Going up to the platform", wait: "Waiting for the train", open: "Doors opening", board: "Step in. Mind the gap", sit: "Find a seat", close: "Doors closing", ride: "On the train", arrive: "Arriving. Doors opening", stand: "Stand up", exit: "Step out. Mind the gap", descend: "Going down to the street", out: "Out of the station", quick: "On the train" };
interface BoardAct { k: "board"; m: Wheels; t: number; p0: Pt; S: Pt; E: Pt; yawGo: number; face: number; walkT: number; driveT: number; hopT: number }
interface AlightAct { k: "alight"; m: Wheels; t: number; p0: Pt; D: Pt; face: number; mountYaw: number }
type Stage = "enter" | "ascend" | "wait" | "open" | "board" | "sit" | "close" | "ride" | "arrive" | "stand" | "exit" | "descend" | "out" | "quick";
interface Trip { stage: Stage; t: number; w: number; from: number; to: number; dir: 1 | -1; x1: number; x2: number; train: THREE.Group | null; pts: THREE.Vector3[]; hide: boolean; p3: THREE.Vector3; run: number }
const SPEEDS: Record<RideMode, number> = { walk: 7, cycle: 11, auto: 15 };
const STOP_NAMES: [string, string][] = [["Market Street", "ಮಾರುಕಟ್ಟೆ ರಸ್ತೆ"], ["Lake Road", "ಕೆರೆ ರಸ್ತೆ"], ["School Lane", "ಶಾಲಾ ರಸ್ತೆ"]];
const METRO_Y = 16.4, METRO_Z = -52, METRO_SPEED = 46;
/** Where the child's feet are when sitting on a cycle or in an auto, and how far the vehicle sits ahead of the child. */
const SEAT: Record<RideMode, number> = { walk: 0, cycle: 0.5, auto: 0.45 };
const AHEAD: Record<RideMode, number> = { walk: 0, cycle: 0.4, auto: 0.65 };
/** The metro platform and the train, in the numbers the boarding walk needs. */
const PLAT_TOP = METRO_Y + FLOOR_Y, PLAT_ZW = -49.3, STAIR_DX = 8.4, STAIR_Z = -47.2, STAIR_TOP = 1.2;
const DOOR_X = -2.4, SEAT_X = -4.5, SEAT_Z = 1.22; // in the train's own terms: the door, and the bench seat just inside it

export interface WorldOptions { /** a few words for what is happening while getting on or off a vehicle or a train; null when it is over */ onStage?: (text: string | null) => void; onRide?: (r: RideInfo | null) => void; /** a rule of the road that just stopped or steered the child's vehicle, in words */ onRule?: (msg: string) => void; /** the engine puts the child back on foot (to walk to a metro station) */ onMode?: (m: RideMode) => void; town?: Town | null; onReach?: (id: string) => void; onBearing?: (deg: number | null) => void; places?: WorldPlace[]; onNear: (id: string | null) => void; avatarColor?: string; reducedMotion?: boolean; onMove?: (x: number, z: number) => void; onView?: (lookAround: boolean) => void }

const STREET_LEN = 310; // three streets end to end: Market Street, Lake Road, School Lane
const X0 = 8;
const toWorldX = (x: number) => X0 + x * 1.05;
const NEAR = 4.4;
const FRIEND_Z = -6.2;

const C = {
  sky: 0xf3d9ab, fog: 0xf3d9ab, road: 0x3b3b46, pave: 0xd9cdb8, kerbA: 0xf4c430, kerbB: 0x222222, white: 0xf4f0e8,
  peach: 0xf0a48a, mint: 0x9ed6c0, butter: 0xf3d77c, sky2: 0x8cc2e6, pink: 0xeeb1c1, lilac: 0xc7b3e6, orange: 0xe9742c, leaf: 0x4e9b4a, leaf2: 0x6bb35a, trunk: 0x8a5a3a,
};

function facadeTex(base: number): THREE.CanvasTexture {
  const col = "#" + base.toString(16).padStart(6, "0");
  return canvasTex(160, 240, (g) => {
    g.fillStyle = col; g.fillRect(0, 0, 160, 240);
    g.fillStyle = "rgba(0,0,0,0.06)"; g.fillRect(0, 0, 160, 18);
    for (let r = 0; r < 3; r++) for (let k = 0; k < 3; k++) {
      const x = 14 + k * 50, y = 16 + r * 62;
      g.fillStyle = "#e9742c"; g.fillRect(x - 4, y - 4, 38, 46);
      g.fillStyle = "#274a73"; g.fillRect(x, y, 30, 38);
      g.fillStyle = "rgba(255,255,255,0.28)"; g.fillRect(x + 3, y + 3, 10, 14);
      g.fillStyle = "#e9742c"; g.fillRect(x - 6, y + 40, 42, 5);
    }
    g.fillStyle = "rgba(0,0,0,0.07)"; g.fillRect(0, 205, 160, 35);
  });
}

function signTex(text: string, bg = "#f6c84a", fg = "#3a2412"): THREE.CanvasTexture {
  return canvasTex(512, 128, (g) => {
    g.fillStyle = bg; g.fillRect(0, 0, 512, 128);
    g.strokeStyle = "#7a3a12"; g.lineWidth = 10; g.strokeRect(5, 5, 502, 118);
    g.fillStyle = fg; g.font = "bold 54px system-ui, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(text, 256, 68, 470);
  });
}

function labelSprite(emoji: string, name: string): THREE.Sprite {
  const t = canvasTex(300, 110, (g) => {
    g.fillStyle = "rgba(30,26,40,0.82)"; g.beginPath(); g.roundRect(4, 14, 292, 84, 24); g.fill();
    g.font = "52px system-ui, sans-serif"; g.textBaseline = "middle"; g.fillText(emoji, 22, 58);
    g.fillStyle = "#fff6e6"; g.font = "bold 40px system-ui, sans-serif"; g.fillText(name, 92, 60, 190);
  });
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false }));
  s.scale.set(3.0, 1.1, 1);
  return s;
}

/** Classmates look different from the pretend friends: a plain figure with a blue label, no emoji. */
function classmateLabel(nick: string, buddy = false): THREE.Sprite {
  const t = canvasTex(360, 110, (g) => {
    g.fillStyle = buddy ? "rgba(122,78,10,0.94)" : "rgba(24,52,96,0.9)"; g.beginPath(); g.roundRect(4, 14, 352, 84, 24); g.fill();
    g.fillStyle = buddy ? "#ffd86b" : "#9fd0ff"; g.font = "bold 24px system-ui, sans-serif"; g.textBaseline = "middle"; g.fillText(buddy ? "\u2605 BUDDY" : "CLASSMATE", 22, 38, 300);
    g.fillStyle = "#ffffff"; g.font = "bold 36px system-ui, sans-serif"; g.fillText(nick, 22, 72, 320);
  });
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false }));
  s.scale.set(3.4, 1.05, 1);
  return s;
}
const AVATAR_COLOURS = [0x3a7bd5, 0x2fa38a, 0x8a5cd6, 0xd6a02f, 0xd65c7a, 0x4f9ad6, 0x6aa84f, 0xd67a3a];
const colourFor = (avatar: string) => AVATAR_COLOURS[[...avatar].reduce((n, ch) => n + ch.charCodeAt(0), 0) % AVATAR_COLOURS.length];

function tree(x: number, z: number, s = 1): THREE.Group {
  const g = new THREE.Group();
  const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.22 * s, 0.3 * s, 2 * s, 6), mat(C.trunk)); trunk.position.y = s;
  g.add(trunk);
  for (const [dx, dy, dz, r, c] of [[0, 3 * s, 0, 1.7 * s, C.leaf], [0.9 * s, 2.5 * s, 0.4 * s, 1.2 * s, C.leaf2], [-0.8 * s, 2.7 * s, -0.3 * s, 1.3 * s, C.leaf]] as const) {
    const b = new THREE.Mesh(new THREE.IcosahedronGeometry(r, 1), mat(c)); b.position.set(dx, dy, dz); g.add(b);
  }
  g.position.set(x, 0, z);
  return g;
}

/** The city's street trees: purple jacaranda and red-orange gulmohar among the plain green ones. */
function streetTree(k: number, x: number, z: number, s: number): THREE.Group {
  const m = ((k % 4) + 4) % 4;
  return m === 0 ? jacaranda(x, z, s) : m === 1 ? gulmohar(x, z, s) : tree(x, z, s);
}

/** A little person with a head, a body, two arms that swing from the shoulder and two legs that bend at the hip and knee (see rig.ts for posing them). */
function person(color: number, scale: number, hair: number, skin = 0xc98f6a): THREE.Group {
  const g = new THREE.Group();
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.34, 0.8, 4, 8), mat(color)); body.position.y = 1.05; body.name = "body";
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.3, 12, 10), mat(skin)); head.position.y = 1.95; head.name = "head";
  const hairM = new THREE.Mesh(new THREE.SphereGeometry(0.32, 12, 8, 0, Math.PI * 2, 0, Math.PI * 0.55), mat(hair)); hairM.position.y = 2.0; hairM.name = "hair";
  g.add(body, head, hairM);
  for (const s of [-1, 1] as const) {
    const side = s < 0 ? "L" : "R";
    const leg = new THREE.Group(); leg.position.set(s * 0.14, 0.6, 0); leg.name = "leg" + side;
    const thigh = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.32, 0.26), mat(0x2d2f45)); thigh.position.y = -0.15;
    const shin = new THREE.Group(); shin.position.y = -0.3; shin.name = "shin" + side;
    const calf = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.3, 0.24), mat(0x2d2f45)); calf.position.y = -0.15;
    const shoe = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.09, 0.34), mat(0x24202a)); shoe.position.set(0, -0.29, 0.05);
    shin.add(calf, shoe); leg.add(thigh, shin); g.add(leg);
    const arm = new THREE.Group(); arm.position.set(s * 0.43, 1.5, 0); arm.name = "arm" + side;
    const sleeve = new THREE.Mesh(new THREE.BoxGeometry(0.15, 0.5, 0.16), mat(color)); sleeve.position.y = -0.25;
    const hand = new THREE.Mesh(new THREE.SphereGeometry(0.09, 6, 5), mat(skin)); hand.position.y = -0.55;
    arm.add(sleeve, hand); g.add(arm);
  }
  g.scale.setScalar(scale);
  return g;
}

function building(w: number, h: number, color: number, x: number, z: number, signText?: string | [string, string]): THREE.Group {
  const g = new THREE.Group();
  const side = mat(color);
  const front = new THREE.MeshLambertMaterial({ map: facadeTex(color) });
  const body = new THREE.Mesh(new THREE.BoxGeometry(w, h, 5), [side, side, side, side, front, side]);
  body.position.y = h / 2; g.add(body);
  g.add(box(w + 0.3, 0.3, 5.3, 0xf2efe6, 0, h, 0));
  for (let i = 0; i < 2; i++) { const t = new THREE.Mesh(new THREE.CylinderGeometry(0.7, 0.7, 1.1, 10), mat(0x1f1f24)); t.position.set(-w / 4 + i * (w / 2), h + 0.85, 0); g.add(t); }
  const awn = new THREE.Mesh(new THREE.BoxGeometry(w * 0.8, 0.12, 1.7), new THREE.MeshLambertMaterial({ map: stripeTex() }));
  awn.position.set(0, 2.9, 3.1); awn.rotation.x = 0.28; g.add(awn);
  if (signText) {
    const s = new THREE.Mesh(new THREE.PlaneGeometry(Math.min(w * 0.75, 6.2), Array.isArray(signText) ? 1.6 : 1.3), new THREE.MeshBasicMaterial({ map: Array.isArray(signText) ? knSignTex(signText[0], signText[1]) : signTex(signText) }));
    s.position.set(0, 3.75, 2.56); g.add(s);
  }
  g.position.set(x, 0, z);
  return g;
}

let _stripe: THREE.CanvasTexture | null = null;
function stripeTex(): THREE.CanvasTexture {
  if (_stripe) return _stripe;
  _stripe = canvasTex(128, 32, (g) => { for (let i = 0; i < 8; i++) { g.fillStyle = i % 2 ? "#fbf3e6" : "#e9742c"; g.fillRect(i * 16, 0, 16, 32); } });
  return _stripe;
}

/** The little set around each friend: a stall, a shop, steps, a bench. Built from boxes, so it stays light. */
function placeProps(id: string, x: number, setting?: string | null): THREE.Group {
  const g = new THREE.Group();
  const add = (...m: THREE.Object3D[]) => m.forEach((o) => g.add(o));
  const z = -7.6;
  const awning = (w: number, y: number, zz: number) => {
    const a = new THREE.Mesh(new THREE.BoxGeometry(w, 0.1, 2), new THREE.MeshLambertMaterial({ map: stripeTex() }));
    a.position.set(0, y, zz); a.rotation.x = 0.25; return a;
  };
  if (id === "kavya") {
    add(box(4.2, 0.9, 1.4, 0xb5835a, 0, 0, z), awning(4.6, 3.1, z + 0.2), box(0.15, 3, 0.15, 0x6b4a2a, -2.2, 0, z - 0.6), box(0.15, 3, 0.15, 0x6b4a2a, 2.2, 0, z - 0.6));
    [0xf6a21e, 0xf8d64e, 0xfdfdf5, 0xe94f8a, 0xf6a21e, 0xf8d64e].forEach((c, i) => { const f = new THREE.Mesh(new THREE.SphereGeometry(0.45, 8, 6), mat(c)); f.position.set(-1.7 + i * 0.68, 1.15, z); g.add(f); });
  } else if (id === "rohan") {
    add(box(3.6, 1, 1.2, 0x56607a, 0, 0, z - 0.6));
    for (const dx of [-1.8, 1.6]) {
      const w1 = new THREE.Mesh(new THREE.TorusGeometry(0.6, 0.06, 6, 18), mat(0x222222)); w1.position.set(dx - 0.65, 0.65, z + 0.6);
      const w2 = w1.clone(); w2.position.x = dx + 0.65;
      const fr = box(1.3, 0.08, 0.08, 0xd2442b, dx, 0.9, z + 0.6);
      add(w1, w2, fr);
    }
    add(awning(4.2, 3, z + 0.3));
  } else if (id === "farhan") {
    const water = new THREE.Mesh(new THREE.PlaneGeometry(9, 4), new THREE.MeshLambertMaterial({ color: 0x6bb7d6, transparent: true, opacity: 0.9 }));
    water.rotation.x = -Math.PI / 2; water.position.set(0, 0.04, z - 3.2); add(water);
    for (let i = 0; i < 3; i++) add(box(6 - i * 0.4, 0.28, 1, 0xcfc4b0, 0, i * 0.28, z - 0.6 + i * 0.0 - i * 0.2));
    add(box(9, 0.9, 0.3, 0xb8ab94, 0, 0, z - 5.3));
  } else if (id === "anjali") {
    for (let i = 0; i < 3; i++) add(box(5.5 - i * 0.5, 0.35, 1.2, i % 2 ? 0xd9a35b : 0xe2b673, 0, i * 0.35, z - 0.4 - i * 0.6));
    const banner = new THREE.Mesh(new THREE.PlaneGeometry(4.5, 1.1), new THREE.MeshBasicMaterial({ map: signTex("Children's Choir", "#b8e0d2"), side: THREE.DoubleSide }));
    banner.position.set(0, 3.2, z - 2.2); add(banner, box(0.12, 3.4, 0.12, 0x6b4a2a, -2.4, 0, z - 2.2), box(0.12, 3.4, 0.12, 0x6b4a2a, 2.4, 0, z - 2.2));
  } else if (id === "ishaan") {
    add(box(3.6, 1, 1.3, 0xc94b4b, 0, 0, z), awning(4.2, 3.2, z + 0.1), box(0.15, 3.2, 0.15, 0x6b4a2a, -2, 0, z - 0.6), box(0.15, 3.2, 0.15, 0x6b4a2a, 2, 0, z - 0.6));
    for (let i = 0; i < 6; i++) { const t = new THREE.Mesh(new THREE.CylinderGeometry(0.17, 0.14, 0.4, 8), mat(0xcfd3d8)); t.position.set(-1.3 + i * 0.52, 1.2, z); g.add(t); }
  } else if (id === "zoya") {
    add(box(2.6, 0.12, 0.7, 0x8a5a3a, 0, 0.6, z + 0.2), box(2.6, 0.7, 0.1, 0x8a5a3a, 0, 0.75, z - 0.1), box(0.12, 0.6, 0.6, 0x4a3a2a, -1.1, 0, z + 0.2), box(0.12, 0.6, 0.6, 0x4a3a2a, 1.1, 0, z + 0.2));
    add(tree(-3.4, z - 1.4, 0.9), tree(3.4, z - 1.8, 1.1));
    const bird = new THREE.Mesh(new THREE.SphereGeometry(0.22, 8, 6), mat(0x3a8bd6)); bird.position.set(1.7, 1.2, z - 0.1); add(bird);
  } else if (id === "dev") {
    add(box(0.15, 3, 0.15, 0x56607a, -2, 0, z - 0.8), box(0.15, 3, 0.15, 0x56607a, 2, 0, z - 0.8), box(4.4, 0.18, 2, 0x56607a, 0, 3, z - 0.3), box(3.8, 0.12, 0.7, 0x8a5a3a, 0, 0.55, z - 0.9));
    const board = new THREE.Mesh(new THREE.PlaneGeometry(1.4, 1.6), new THREE.MeshBasicMaterial({ map: signTex("BUS STOP", "#2f6fb3", "#fff") })); board.position.set(2.8, 2.2, z); add(board, box(0.1, 2.2, 0.1, 0x56607a, 2.8, 0, z));
  } else if (id === "lakshmi") {
    add(box(0.5, 3.2, 0.5, 0xd9cdb8, -2.2, 0, z - 0.4), box(0.5, 3.2, 0.5, 0xd9cdb8, 2.2, 0, z - 0.4), box(5.2, 0.5, 0.6, 0xd9cdb8, 0, 3.2, z - 0.4));
    [[0xe94f8a, 1.1], [0xf6a21e, 0.8], [0x4fb3a1, 0.5]].forEach(([c, r]) => { const d = new THREE.Mesh(new THREE.CircleGeometry(r as number, 20), new THREE.MeshBasicMaterial({ color: c as number })); d.rotation.x = -Math.PI / 2; d.position.set(0, 0.03, z + 1.1); g.add(d); });
    const sb = new THREE.Mesh(new THREE.PlaneGeometry(3, 0.8), new THREE.MeshBasicMaterial({ map: signTex("PARK ROAD", "#2f7a4a", "#fff") })); sb.position.set(0, 3.8, z - 0.1); add(sb);
  } else if (id === "tarun") {
    const board = new THREE.Mesh(new THREE.PlaneGeometry(1.7, 1.7), new THREE.MeshLambertMaterial({ map: canvasTex(128, 128, (c) => { for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) { c.fillStyle = (i + j) % 2 ? "#3a2a1a" : "#e8d6a8"; c.fillRect(i * 16, j * 16, 16, 16); } }) }));
    board.rotation.x = -Math.PI / 2; board.position.set(0, 1.14, z + 0.2);
    add(box(2.3, 0.12, 2.3, 0x8a5a3a, 0, 1.0, z + 0.2), box(0.2, 1.0, 0.2, 0x6b4a2a, -0.95, 0, z - 0.8), box(0.2, 1.0, 0.2, 0x6b4a2a, 0.95, 0, z + 1.2), board, tree(-3.4, z - 1.6, 1.4));
  } else if (id === "meera") {
    const water = new THREE.Mesh(new THREE.PlaneGeometry(14, 6), new THREE.MeshLambertMaterial({ color: 0x6bb7d6, transparent: true, opacity: 0.9 })); water.rotation.x = -Math.PI / 2; water.position.set(0, 0.04, z - 4.2); add(water);
    for (let i = 0; i < 6; i++) add(box(1.05, 0.14, 5.6, 0x8a5a3a, -2.9 + i * 1.16, 0.45, z - 1.6));
    for (const dx of [-3.2, 3.2]) add(box(0.2, 0.9, 0.2, 0x5a3a22, dx, 0, z - 4.2));
  } else if (id === "irfan") {
    add(box(5.4, 4.2, 0.5, 0xc9b99a, 0, 0, z - 1.4), box(2.8, 2.3, 0.1, 0xf7e7a8, 0, 1.1, z - 1.12), box(3.2, 0.2, 0.7, 0x8a5a3a, 0, 0.95, z - 1.0));
    [[0xd2442b, 0.5], [0x3a7bd5, 0.4], [0x2fa38a, 0.55], [0xd6a02f, 0.35]].forEach(([c, hh], i) => add(box(0.28, hh as number, 0.5, c as number, -0.9 + i * 0.5, 1.05, z - 1.0)));
  } else if (id === "sneha") {
    [[0xe94f8a, 1.5], [0xf6a21e, 1.15], [0x4fb3a1, 0.8], [0x8a5cd6, 0.45]].forEach(([c, r]) => { const d = new THREE.Mesh(new THREE.CircleGeometry(r as number, 24), new THREE.MeshBasicMaterial({ color: c as number })); d.rotation.x = -Math.PI / 2; d.position.set(0, 0.03 + (1.5 - (r as number)) * 0.01, z + 1.4); add(d); });
    add(box(0.25, 2.4, 0.25, 0xd9cdb8, -2.4, 0, z - 0.4), box(0.25, 2.4, 0.25, 0xd9cdb8, 2.4, 0, z - 0.4), box(5, 0.3, 0.4, 0xd9cdb8, 0, 2.4, z - 0.4));
  } else if (id === "karthik") {
    const net = new THREE.Mesh(new THREE.PlaneGeometry(7, 2.8), new THREE.MeshBasicMaterial({ color: 0x2f7a4a, transparent: true, opacity: 0.35, side: THREE.DoubleSide })); net.position.set(0, 1.4, z - 1.2); add(net);
    for (const dx of [-3.5, 3.5]) add(box(0.14, 3, 0.14, 0x4a4a52, dx, 0, z - 1.2));
    add(box(7, 0.12, 0.12, 0x4a4a52, 0, 2.9, z - 1.2));
    for (const dx of [-0.25, 0, 0.25]) add(box(0.06, 0.9, 0.06, 0xf1e2b8, dx, 0, z + 1.6));
  } else if (id === "pooja") {
    add(box(0.7, 3.6, 0.7, 0xd9cdb8, -2.6, 0, z - 0.4), box(0.7, 3.6, 0.7, 0xd9cdb8, 2.6, 0, z - 0.4), box(6.2, 0.7, 0.8, 0xd9cdb8, 0, 3.6, z - 0.4));
    const sb = new THREE.Mesh(new THREE.PlaneGeometry(4, 0.8), new THREE.MeshBasicMaterial({ map: signTex("SCHOOL GATE", "#2f6fb3", "#fff") })); sb.position.set(0, 4.3, z - 0.0); add(sb);
  } else if (id === "rishi") {
    add(box(8, 2.5, 2.3, 0xf2c316, 0, 0.6, z - 1.0), box(8.05, 0.12, 2.35, 0x222222, 0, 1.55, z - 1.0));
    for (let i = 0; i < 6; i++) add(box(0.9, 0.7, 0.06, 0x2a3a4a, -3 + i * 1.2, 1.9, z + 0.18));
    for (const dx of [-2.6, 2.6]) { const w = new THREE.Mesh(new THREE.CylinderGeometry(0.55, 0.55, 0.35, 12), mat(0x222222)); w.rotation.x = Math.PI / 2; w.position.set(dx, 0.55, z + 0.1); add(w); }
  } else if (id === "samar") {
    add(box(0.15, 3, 0.15, 0x56607a, -2.2, 0, z - 0.2), box(0.15, 3, 0.15, 0x56607a, 2.2, 0, z - 0.2), box(4.6, 0.15, 0.15, 0x56607a, 0, 3, z - 0.2));
    for (const dx of [-1, 1]) add(box(0.04, 2.3, 0.04, 0xaaaaaa, dx, 0.7, z - 0.2), box(0.8, 0.1, 0.4, 0xe9742c, dx, 0.6, z - 0.2));
  } else if (id === "nisha") {
    add(box(5, 0.35, 3.4, 0xe3cf9c, 0, 0, z - 0.2), box(5.4, 0.12, 3.8, 0x8a5a3a, 0, 0.35, z - 0.2));
    for (const [dx, hh] of [[-1.2, 0.9], [0, 1.3], [1.3, 0.7]]) { const t = new THREE.Mesh(new THREE.ConeGeometry(0.5, hh, 8), mat(0xe9d6a6)); t.position.set(dx, 0.4 + hh / 2, z - 0.2); add(t); }
  } else {
    genericProps(id, setting, z).forEach((o) => add(o));
  }
  g.position.set(x, 0, 0);
  return g;
}

// ── the three streets ───────────────────────────────────────────────────────
const MARKET_X = toWorldX(4);
const STREET_EDGES = [toWorldX(100.5), toWorldX(190.5)]; // where Lake Road and School Lane begin, in world units
const districtOf = (wx: number) => (wx < STREET_EDGES[0] ? 0 : wx < STREET_EDGES[1] ? 1 : 2);
const DISTRICT_COLOURS = [
  [C.peach, C.mint, C.butter, C.sky2, C.pink, C.lilac],
  [C.mint, C.sky2, C.lilac, C.butter, 0xb8dfe0, C.mint],
  [C.butter, C.peach, C.pink, C.mint, 0xf2d9a0, C.sky2],
];
const DISTRICT_SHOPS: [string, string][][] = [
  [["ನಮ್ಮ ಫಿಲ್ಟರ್ ಕಾಫಿ", "Namma Filter Kaapi"], ["ಅಯ್ಯಂಗಾರ್ ಬೇಕರಿ", "Iyengar Bakery"], ["ಸಾಯಿ ಮೆಡಿಕಲ್ಸ್", "Sai Medicals"], ["ತಾಜಾ ಜ್ಯೂಸ್", "Fresh Juice"], ["ಲೇಖನ ಸಾಮಗ್ರಿ", "Stationery"], ["ಟೈಲರ್", "Tailor"], ["ಇಡ್ಲಿ ಮನೆ", "Idli Mane"], ["ದರ್ಶಿನಿ", "Darshini"]],
  [["ದೋಣಿ ವಿಹಾರ", "Boat Rides"], ["ಎಳನೀರು", "Tender Coconut"], ["ಮೀನು ಅಂಗಡಿ", "Fish Stall"], ["ಗಾಳಿಪಟ ಅಂಗಡಿ", "Kite Shop"], ["ಕೆರೆ ಕೆಫೆ", "Lake Cafe"], ["ದುರ್ಬೀನು", "Binoculars"], ["ಐಸ್ ಗೋಲಾ", "Ice Gola"], ["ಹಕ್ಕಿ ಕಾಳು", "Bird Seed"]],
  [["ಪುಸ್ತಕ ಮತ್ತು ಪೆನ್", "Books & Pens"], ["ಸಮವಸ್ತ್ರ", "Uniforms"], ["ಶಾಲಾ ಬ್ಯಾಗ್", "School Bags"], ["ಕ್ರೀಡಾ ಸಾಮಗ್ರಿ", "Sports Goods"], ["ಲೇಖನ ಸಾಮಗ್ರಿ", "Stationery"], ["ತಿಂಡಿ ಅಂಗಡಿ", "Snack Bar"], ["ಕಲಾ ಸಾಮಗ್ರಿ", "Art Supplies"], ["ಜೆರಾಕ್ಸ್ ಕೇಂದ್ರ", "Copy Centre"]],
];

/** A banner on posts across the road: the name of the street you are entering. */
function gantry(wx: number, text: string, kn: string): THREE.Group {
  const g = new THREE.Group();
  for (const z of [-8.7, 9.0]) g.add(box(0.3, 7.4, 0.3, 0x4a3f55, wx, 0, z));
  g.add(box(0.25, 0.25, 18.2, 0x4a3f55, wx, 7.2, 0.15));
  const tex = knSignTex(kn, text.toUpperCase(), "#1e1a28", "#f6c63a");
  for (const face of [1, -1]) { // one board facing each way, so the words read correctly from either direction
    const banner = new THREE.Mesh(new THREE.PlaneGeometry(14, 2.4), new THREE.MeshBasicMaterial({ map: tex }));
    banner.rotation.y = (face * Math.PI) / 2; banner.position.set(wx + face * 0.02, 5.9, 0.15); g.add(banner);
  }
  return g;
}

/** The child's own stall: a counter, a striped awning, crates of fruit and bunting. */
function marketStall(wx: number): THREE.Group {
  const g = new THREE.Group();
  const z = -7.6;
  g.add(box(5.4, 1, 1.5, 0xb5835a, wx, 0, z), box(0.18, 3.4, 0.18, 0x6b4a2a, wx - 2.8, 0, z - 0.7), box(0.18, 3.4, 0.18, 0x6b4a2a, wx + 2.8, 0, z - 0.7));
  const aw = new THREE.Mesh(new THREE.BoxGeometry(6, 0.12, 2.4), new THREE.MeshLambertMaterial({ map: stripeTex() })); aw.position.set(wx, 3.4, z + 0.1); aw.rotation.x = 0.25; g.add(aw);
  const fruit = [0xe94f3a, 0xf6a21e, 0x6bb35a, 0xf8d64e, 0xe94f3a, 0xf6a21e, 0x6bb35a];
  fruit.forEach((c, i) => { const f = new THREE.Mesh(new THREE.SphereGeometry(0.34, 8, 6), mat(c)); f.position.set(wx - 2.1 + i * 0.7, 1.35, z); g.add(f); });
  g.add(box(1.1, 0.7, 0.9, 0xc9a06b, wx - 3.7, 0, z + 0.9), box(1.1, 0.7, 0.9, 0xc9a06b, wx + 3.7, 0, z + 0.9));
  const board = new THREE.Mesh(new THREE.PlaneGeometry(4.6, 1), new THREE.MeshBasicMaterial({ map: signTex("MARKET DAY", "#f6c63a", "#3a2412") }));
  board.position.set(wx, 4.7, z - 0.4); g.add(board);
  const flags = [0xe94f8a, 0xf6a21e, 0x4fb3a1, 0x4a9bd6, 0xe9742c];
  for (let i = 0; i < 11; i++) g.add(box(0.34, 0.5, 0.04, flags[i % flags.length], wx - 3.4 + i * 0.68, 3.55 - Math.abs(i - 5) * 0.03, z + 1.35));
  return g;
}

function hash(id: string): number { let h = 0; for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0; return h; }

/** Places for the friends who do not have a model of their own, by how the place is used. */
function genericProps(id: string, setting: string | null | undefined, z: number): THREE.Object3D[] {
  const out: THREE.Object3D[] = [];
  const h = hash(id);
  const counter = [0xc94b4b, 0x3a7bd5, 0x2fa38a, 0xd6a02f, 0x8a5cd6, 0xd65c7a][h % 6];
  const pops = [[0xe94f3a, 0xf6a21e, 0xf8d64e], [0x4a9bd6, 0xe94f8a, 0xfdfdf5], [0x6bb35a, 0xf6a21e, 0xe9742c]][h % 3];
  if (setting === "bench") {
    out.push(box(2.8, 0.12, 0.8, 0x8a5a3a, 0, 0.6, z + 0.2), box(2.8, 0.8, 0.1, 0x8a5a3a, 0, 0.75, z - 0.15), box(0.12, 0.6, 0.6, 0x4a3a2a, -1.2, 0, z + 0.2), box(0.12, 0.6, 0.6, 0x4a3a2a, 1.2, 0, z + 0.2), tree(-3.4, z - 1.6, 1), tree(3.6, z - 2, 1.2));
  } else if (setting === "steps") {
    for (let i = 0; i < 3; i++) out.push(box(5.4 - i * 0.6, 0.3, 1.1, 0xd6cab2, 0, i * 0.3, z - 0.3 - i * 0.55));
  } else if (setting === "play") {
    const wheel = new THREE.Mesh(new THREE.CylinderGeometry(1.5, 1.5, 0.18, 16), mat(counter)); wheel.position.set(0, 0.5, z + 0.2); out.push(wheel);
    for (let i = 0; i < 4; i++) { const a = i * Math.PI / 2; out.push(box(0.1, 1.2, 0.1, 0xefe9dc, Math.cos(a) * 1.3, 0.5, z + 0.2 + Math.sin(a) * 1.3)); }
    out.push(box(0.2, 1.0, 0.2, 0x56607a, 0, 0, z + 0.2), tree(-3.4, z - 1.6, 1), tree(3.4, z - 1.9, 1.1));
  } else {
    out.push(box(3.8, 1, 1.3, counter, 0, 0, z), box(0.15, 3.1, 0.15, 0x6b4a2a, -2.1, 0, z - 0.6), box(0.15, 3.1, 0.15, 0x6b4a2a, 2.1, 0, z - 0.6));
    const aw = new THREE.Mesh(new THREE.BoxGeometry(4.4, 0.1, 2), new THREE.MeshLambertMaterial({ map: stripeTex() })); aw.position.set(0, 3.1, z + 0.2); aw.rotation.x = 0.25; out.push(aw);
    for (let i = 0; i < 6; i++) { const f = new THREE.Mesh(new THREE.SphereGeometry(0.3, 8, 6), mat(pops[i % 3])); f.position.set(-1.4 + i * 0.56, 1.3, z); out.push(f); }
  }
  return out;
}

const LAMP_ON = [0xff3b30, 0xffb02e, 0x34c759], LAMP_OFF = [0x3a1512, 0x3a2a10, 0x12301a];
/** A traffic signal on a pole, its three lamps turned towards oncoming traffic (face -1 looks towards -x, for traffic going east). */
function signalHead(face: 1 | -1): { g: THREE.Group; lamps: THREE.MeshBasicMaterial[] } {
  const g = new THREE.Group();
  g.add(box(0.14, 3.2, 0.14, 0x2a2a30, 0, 0, 0), box(0.4, 1.3, 0.46, 0x1b1b20, 0, 3.0, 0));
  const lamps = LAMP_OFF.map((c, k) => {
    const m = new THREE.MeshBasicMaterial({ color: c });
    const d = new THREE.Mesh(new THREE.CircleGeometry(0.15, 14), m);
    d.position.set(face * 0.21, 4.05 - k * 0.38, 0); d.rotation.y = face * Math.PI / 2;
    g.add(d);
    return m;
  });
  return { g, lamps };
}
const showLight = (lamps: THREE.MeshBasicMaterial[], l: Light) => lamps.forEach((m, k) => m.color.setHex((l === "red" ? 0 : l === "amber" ? 1 : 2) === k ? LAMP_ON[k] : LAMP_OFF[k]));

export class Neighbourhood3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(50, 1, 0.1, 190);
  private avatar: THREE.Group;
  private ring: THREE.Mesh;
  private friends: { f: WorldFriend; obj: THREE.Group; marker: THREE.Mesh; label: THREE.Sprite }[] = [];
  private places: { p: WorldPlace; marker: THREE.Mesh; wx: number }[] = [];
  private traffic: BengaluruSet | null = null;
  private mode: RideMode = "walk";
  private cross: Crossing[] = [];
  private heads: { lamps: THREE.MeshBasicMaterial[][]; shown: Light | null }[] = [];
  private sayText = "";
  private saidAt = -99;
  private stuck = 0;
  private inSlow = false;
  private onBridgeNow = false;
  private mount: THREE.Group | null = null;
  private stops: MetroStop[] = [];
  private pendingRide: number | null = null;
  private trip: Trip | null = null; // a metro trip: walk to the platform, board, ride, get off
  private act: BoardAct | AlightAct | null = null; // getting on or off a cycle or an auto
  private want: RideMode = "walk"; // what the child asked to be on
  private rideAfter: number | null = null; // a metro ride to start once the child is on foot
  private leaving: { obj: THREE.Group; kind: Wheels; t: number; dx: number; dz: number }[] = [];
  private departing: { obj: THREE.Group; dir: 1 | -1; t: number }[] = [];
  private waitSince: number | null = null; private retryAt = 0; // waiting for a gap in the traffic before an auto or cycle can pull in
  private pedal = 0; private roll = 0;
  private pz: Pose | null = null; // how the avatar's limbs are set this frame; null means by what the child is riding
  private rideLift = 0;
  private walkers: { obj: THREE.Group; dir: number; speed: number; z: number }[] = [];
  private keys = new Set<string>();
  private pad = { dx: 0, dz: 0 };
  private path: Pt[] = []; // waypoints still to walk, along the streets
  private town: Town | null = null;
  private targets: { id: string; x: number; z: number; r: number }[] = [];
  private reached = new Set<string>();
  private guide: Pt | null = null;
  private lastBearing = 0;
  private routeMesh: THREE.InstancedMesh | null = null;
  private raf = 0;
  private last = 0;
  private near: string | null = null;
  private ro: ResizeObserver;
  private visible = false;
  private yaw = Math.PI / 2;
  private t = 0;
  private raycaster = new THREE.Raycaster();
  private ground: THREE.Mesh;
  private disposed = false;
  private remotes = new Map<string, { obj: THREE.Group; tx: number; tz: number; buddy: boolean; label: THREE.Sprite; nick: string }>();
  private lastReport = 0;
  private bubbles: { s: THREE.Sprite; parent: THREE.Object3D; t0: number; y: number }[] = [];
  private lastSent = { x: NaN, z: NaN };
  private beacon: THREE.Group | null = null;
  private festival: THREE.Group | null = null;
  private festivalLevel = 0;
  /** The street landmarks earned so far: how many are standing, and each one's scene and the time it appeared (for the pop-in). */
  private landmarkCount = -1;
  private landmarkObjs: { g: THREE.Group; born: number }[] = [];
  // looking around: the view can be turned and tilted while standing still. yawOff is radians (positive turns the view left).
  private yawOff = 0;
  private pitch = 0;
  private firstPerson = false;
  private turn = 0;
  private lookAt = new THREE.Vector3();
  private drag: { sx: number; sy: number; lx: number; ly: number; moved: boolean } | null = null;

  constructor(private host: HTMLElement, friends: WorldFriend[], private opts: WorldOptions) {
    this.town = opts.town ?? null;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "low-power" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    host.appendChild(this.renderer.domElement);
    this.renderer.domElement.style.cssText = "display:block;width:100%;height:100%;touch-action:none;outline:none";
    this.renderer.domElement.tabIndex = 0;
    this.renderer.domElement.setAttribute("aria-label", "The neighbourhood street. Use the arrow keys to walk, and drag or press Q and E to look around.");

    this.scene.background = new THREE.Color(C.sky);
    this.scene.fog = new THREE.Fog(C.fog, 45, 150);
    this.scene.add(new THREE.HemisphereLight(0xfff1d6, 0xb9a98c, 1.05));
    const sun = new THREE.DirectionalLight(0xfff0cf, 1.35); sun.position.set(-30, 50, 25); this.scene.add(sun);

    // ground: pavement, road, kerbs, lane marks, crossings
    const pave = new THREE.Mesh(new THREE.PlaneGeometry(STREET_LEN + 80, 170), mat(C.pave)); pave.rotation.x = -Math.PI / 2; pave.position.set(STREET_LEN / 2, -0.01, -10); this.scene.add(pave);
    this.ground = pave;
    const road = new THREE.Mesh(new THREE.PlaneGeometry(STREET_LEN + 80, 8), mat(C.road)); road.rotation.x = -Math.PI / 2; road.position.set(STREET_LEN / 2, 0.01, 0); this.scene.add(road);
    for (let x = 0; x < STREET_LEN; x += 3) {
      if (this.nearJunction(x, 4.4)) continue; // a cross street joins the lane here
      const c = Math.floor(x / 3) % 2 ? C.kerbA : C.kerbB;
      this.scene.add(box(1.6, 0.18, 0.5, c, x, 0, -4.2)); this.scene.add(box(1.6, 0.18, 0.5, c, x, 0, 4.2));
    }
    for (let x = 0; x < STREET_LEN; x += 6) if (!this.nearJunction(x, 4.8)) this.scene.add(box(2.4, 0.02, 0.18, C.white, x, 0.01, 0));
    for (const st of opts.town?.streets ?? []) for (let i = 0; i < 7; i++) this.scene.add(box(0.5, 0.02, 7, C.white, st.x + 4.6 + i * 0.95, 0.02, 0)); // a zebra crossing beside each junction

    // far side: shopfronts
    for (let x = -4, i = 0; x < STREET_LEN + 8; x += 11.5, i++) {
      if (this.nearJunction(x, 9.6)) continue; // the cross street runs through here
      const d = districtOf(x), colours = DISTRICT_COLOURS[d], shops = DISTRICT_SHOPS[d];
      this.scene.add(building(10.6, (d === 1 ? 6 : 9) + ((i * 5) % 6), colours[i % colours.length], x, -13.5, shops[i % shops.length]));
    }
    // second row, taller, further back. On Lake Road the lake is there instead; on School Lane there is a playground behind the school.
    for (let x = -10, i = 0; x < STREET_LEN + 12; x += 13, i++) {
      const d = districtOf(x);
      if (this.nearJunction(x, 19)) continue; // room for the cross street and the buildings along it
      if (d === 1) { if (i % 2) this.scene.add(streetTree(i + 1, x, -22, 2.2)); continue; }
      this.scene.add(building(12, 16 + ((i * 7) % 8), DISTRICT_COLOURS[d][(i + 2) % 6], x, -24));
    }
    const lake = new THREE.Mesh(new THREE.PlaneGeometry(STREET_EDGES[1] - STREET_EDGES[0], 24), new THREE.MeshLambertMaterial({ color: 0x6bb7d6 }));
    lake.rotation.x = -Math.PI / 2; lake.position.set((STREET_EDGES[0] + STREET_EDGES[1]) / 2, 0.03, -62); this.scene.add(lake);
    const school = building(28, 11, 0xf3e3b5, (STREET_EDGES[1] + STREET_LEN) / 2 - 14, -30.5, "Neighbourhood School"); // between Library Road and Playground Road
    this.scene.add(school);
    this.scene.add(box(0.12, 9, 0.12, 0xcccccc, STREET_EDGES[1] + 14, 0, -22), box(1.8, 1, 0.05, 0xff9933, STREET_EDGES[1] + 14.9, 8, -22));
    for (const [wx, name, kn] of [[STREET_EDGES[0], "Lake Road", "ಕೆರೆ ರಸ್ತೆ"], [STREET_EDGES[1], "School Lane", "ಶಾಲಾ ರಸ್ತೆ"]] as [number, string, string][]) this.scene.add(gantry(wx, name, kn));
    this.scene.add(marketStall(MARKET_X));
    // viaduct
    const via = box(STREET_LEN + 100, 1.4, 7, 0xd8d0c0, STREET_LEN / 2, 15, -52); this.scene.add(via);
    for (let x = -30; x < STREET_LEN + 60; x += 16) if (!this.nearJunction(x, 5)) this.scene.add(box(2, 15, 2.4, 0xcfc7b6, x, 0, -52));
    // the metro's purple bands on the pillars, a glass house by the lake, a domed hall behind the school
    for (let x = -30; x < STREET_LEN + 60; x += 16) if (!this.nearJunction(x, 5)) this.scene.add(box(2.1, 0.7, 2.5, 0x7b3fa0, x, 13.6, -52));
    this.scene.add(glassHouse((STREET_EDGES[0] + STREET_EDGES[1]) / 2 - 20, -36));
    this.scene.add(stateHall(STREET_EDGES[1] + 62, -92));
    // the road: auto-rickshaws and buses that give way, and the metro train on the viaduct
    this.traffic = buildTraffic(STREET_LEN, !opts.reducedMotion);
    this.scene.add(this.traffic.group);
    // a zebra crossing beside each junction has a signal for each direction and a stop line before it
    this.cross = crossings(this.town);
    for (const c of this.cross) {
      const e = signalHead(-1), w = signalHead(1);
      e.g.position.set(c.poleEast, 0, -4.9); w.g.position.set(c.poleWest, 0, 4.9);
      this.scene.add(e.g, w.g, box(0.35, 0.02, 3.6, C.white, c.stopEast, 0.015, -2.05), box(0.35, 0.02, 3.6, C.white, c.stopWest, 0.015, 2.05));
      this.heads.push({ lamps: [e.lamps, w.lamps], shown: null });
    }
    // street life along the far pavement, clear of the friends' places
    const taken = [MARKET_X, ...friends.map((f) => toWorldX(f.x)), ...(opts.places ?? []).map((p) => toWorldX(p.x))];
    const freeAt = (x: number, r = 7) => !this.nearJunction(x, 7) && taken.every((tx) => Math.abs(tx - x) > r);
    for (let x = 31, i = 0; x < STREET_LEN - 12; x += 38, i++) {
      if (!freeAt(x)) continue;
      const d = districtOf(x);
      if (d === 1) this.scene.add(coconutCart(x, -9.4)); else if (i % 2) this.scene.add(flowerMat(x, -9.4));
    }
    // Namma Metro stations on the pavement, one near the start of each street, clear of the friends' places
    STOP_NAMES.forEach(([name, kn], k) => {
      const lo = [14, STREET_EDGES[0] + 8, STREET_EDGES[1] + 8][k], hi = lo + 70, want = lo + (k === 0 ? 12 : 8); // each station stays inside its own street
      const spots: number[] = [];
      for (let x = lo; x <= hi; x += 2) spots.push(x);
      spots.sort((a, b) => Math.abs(a - want) - Math.abs(b - want));
      const x = spots.find((c) => freeAt(c, 7) && !this.nearJunction(c, 10)) ?? want;
      this.stops.push({ name, kn, x });
      this.scene.add(metroStation(x, -9.4));
      this.scene.add(metroPlatform(x, METRO_Y, METRO_Z, kn, name), box(19, 1.4, 1.7, 0xd8d0c0, x, 15, -47.9)); // the platform beside the track, and the deck widened beneath it
    });
    // poles and wires
    const poleXs: number[] = [];
    for (let x = 6; x < STREET_LEN; x += 17) { if (this.nearJunction(x, 5)) continue; poleXs.push(x); this.scene.add(box(0.28, 9, 0.28, 0xb8a98c, x, 0, 5.2)); this.scene.add(box(2.4, 0.18, 0.18, 0xb8a98c, x, 8, 5.2)); }
    for (let i = 0; i < poleXs.length - 1; i++) for (const dy of [7.9, 7.3]) {
      const pts = [new THREE.Vector3(poleXs[i], dy, 5.2), new THREE.Vector3((poleXs[i] + poleXs[i + 1]) / 2, dy - 0.9, 5.2), new THREE.Vector3(poleXs[i + 1], dy, 5.2)];
      this.scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(new THREE.QuadraticBezierCurve3(pts[0], pts[1], pts[2]).getPoints(12)), new THREE.LineBasicMaterial({ color: 0x2a2a2a })));
    }
    for (let i = 0; i < poleXs.length - 1; i += 2) this.scene.add(flagString(poleXs[i], poleXs[i + 1], 7.7, 5.2)); // state-coloured flags between every other pair of poles
    // near side: low railing and trees (kept low so the camera sees past them)
    for (let x = 0; x < STREET_LEN; x += 2.4) if (!this.nearJunction(x, 4.0)) this.scene.add(box(0.12, 1.1, 0.12, 0x2f7a4a, x, 0, 8.6));
    { // the rail's top bar, in lengths between the cross streets
      let from = 0;
      for (const [a, b] of [...(opts.town?.streets ?? []).map((st) => [st.x - 3.9, st.x + 3.9]), [STREET_LEN, STREET_LEN]]) { if (a > from) this.scene.add(box(a - from, 0.1, 0.12, 0x2f7a4a, (from + a) / 2, 1, 8.6)); from = Math.max(from, b); }
    }
    for (let x = 4; x < STREET_LEN; x += 13) if (!this.nearJunction(x + (x % 3), 5.5)) this.scene.add(streetTree(Math.round(x / 13), x + (x % 3), 14.5, 1.2));

    // behind the child, across the railing: low houses and trees, so turning around is worth it
    for (let x = -8, i = 0; x < STREET_LEN + 12; x += 15, i++) {
      const d = districtOf(x);
      if (this.nearJunction(x, 20)) continue; // the homes along the cross streets are here instead
      const h = building(12.5, 5 + ((i * 3) % 5), DISTRICT_COLOURS[d][(i + 3) % 6], x, 24);
      h.rotation.y = Math.PI; this.scene.add(h);
      if (i % 2) this.scene.add(streetTree(i, x + 7, 17, 1.5));
    }

    if (opts.town) this.buildTown(opts.town);

    // places and friends
    for (const f of friends) {
      const wx = toWorldX(f.x);
      this.scene.add(placeProps(f.id, wx, f.setting));
      const sign = new THREE.Mesh(new THREE.PlaneGeometry(3.4, 0.85), new THREE.MeshBasicMaterial({ map: signTex(f.place, "#fbe9c6") }));
      sign.position.set(wx, 4.6, -9.8); this.scene.add(sign);
      const hues = [0xe9742c, 0x4a9bd6, 0xd6558a, 0x3aa88a, 0x9a6ad6, 0xd6a13a, 0x5a7ad6, 0xd65a5a];
      const obj = person(hues[this.friends.length % hues.length], f.role === "junior" ? 0.72 : 1, [0x1b1b22, 0x3a2a1a, 0x5a3a2a][this.friends.length % 3]);
      obj.position.set(wx, 0, FRIEND_Z); obj.rotation.y = Math.PI * 0.15; this.scene.add(obj);
      const label = labelSprite(f.emoji, f.name); label.position.set(wx, (f.role === "junior" ? 1.9 : 2.8) + 0.9, FRIEND_Z); this.scene.add(label);
      const marker = new THREE.Mesh(new THREE.RingGeometry(1.0, 1.25, 32), new THREE.MeshBasicMaterial({ color: 0xf6c63a, transparent: true, opacity: 0, side: THREE.DoubleSide }));
      marker.rotation.x = -Math.PI / 2; marker.position.set(wx, 0.05, FRIEND_Z); this.scene.add(marker);
      this.friends.push({ f, obj, marker, label });
    }
    for (const p of opts.places ?? []) {
      const wx = toWorldX(p.x);
      const marker = new THREE.Mesh(new THREE.RingGeometry(1.3, 1.6, 32), new THREE.MeshBasicMaterial({ color: 0xf6c63a, transparent: true, opacity: 0.4, side: THREE.DoubleSide }));
      marker.rotation.x = -Math.PI / 2; marker.position.set(wx, 0.05, FRIEND_Z + 1.4); this.scene.add(marker);
      const label = labelSprite(p.emoji, p.name); label.position.set(wx, 5.6, FRIEND_Z); this.scene.add(label);
      this.places.push({ p, marker, wx });
    }
    // passers-by: background only, not friends
    if (!opts.reducedMotion) {
      const shirts = [0x2e8b57, 0xe0c060, 0x6a7fd0, 0xd65c7a, 0x8a5cd6, 0xe9742c, 0x3aa88a, 0x4f9ad6];
      const hairs = [0x222222, 0x3a2a1a, 0x5a3a2a, 0x888888];
      const skins = [0xc98f6a, 0xdfa27c, 0xa87250, 0xe8b894];
      for (let i = 0; i < 42; i++) {
        const small = i % 5 === 0; // children walk the street too, a little slower
        const p = person(shirts[i % shirts.length], small ? 0.7 : 0.9 + (i % 3) * 0.05, hairs[i % hairs.length], skins[(i * 3) % skins.length]);
        const z = i % 3 === 0 ? -5 : i % 3 === 1 ? 5.6 : -4.7; // all on the footpath, never on the road
        p.position.set(4 + i * 7.3, 0, z); this.scene.add(p);
        this.walkers.push({ obj: p, dir: i % 2 ? 1 : -1, speed: (small ? 0.9 : 1.2) + (i % 4) * 0.3, z });
      }
    }

    // the child: arrives as a pale ghost
    this.avatar = person(new THREE.Color(opts.avatarColor ?? "#ff7a2f").getHex(), 1, 0xe9742c, 0xdfa27c);
    this.avatar.position.set(X0 - 2, 0, 1.5); this.scene.add(this.avatar);
    this.ring = new THREE.Mesh(new THREE.RingGeometry(0.9, 1.1, 32), new THREE.MeshBasicMaterial({ color: 0xf6c63a, side: THREE.DoubleSide }));
    this.ring.rotation.x = -Math.PI / 2; this.ring.position.y = 0.06; this.scene.add(this.ring);
    this.applyVisibility();

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.resize();
    window.addEventListener("keydown", this.onKey);
    window.addEventListener("keyup", this.onKeyUp);
    const el = this.renderer.domElement;
    el.addEventListener("pointerdown", this.onDown);
    el.addEventListener("pointermove", this.onMovePtr);
    el.addEventListener("pointerup", this.onUp);
    el.addEventListener("pointercancel", this.onCancel);
    this.snapCamera();
    this.raf = requestAnimationFrame(this.loop);
  }

  // ─── input ────────────────────────────────────────────────────────────────
  private onKey = (e: KeyboardEvent) => {
    const k = e.key.toLowerCase();
    const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement;
    if (["arrowup", "arrowdown", "arrowleft", "arrowright", "w", "a", "s", "d"].includes(k) && !typing) {
      this.keys.add(k); this.path = []; this.pendingRide = null; e.preventDefault();
    } else if (["q", "e", "z", "x"].includes(k) && !typing && !e.metaKey && !e.ctrlKey) {
      this.keys.add(k); e.preventDefault(); // q and e turn the view, z and x tilt it
    } else if (k === "escape" && (this.trip || this.act)) {
      this.skipTrip(); // cut a metro trip, or a getting-on, short
    } else if (k === "r" && !typing && !e.metaKey && !e.ctrlKey) {
      this.resetView();
    } else if (k === "l" && !typing && !e.metaKey && !e.ctrlKey) {
      this.opts.onView?.(this.toggleLookAround());
    }
  };
  private onKeyUp = (e: KeyboardEvent) => { this.keys.delete(e.key.toLowerCase()); };
  /** A short tap walks there; a drag turns the view (the scene follows the finger, like turning a globe). */
  private tapWalk(e: PointerEvent) {
    const r = this.renderer.domElement.getBoundingClientRect();
    this.raycaster.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), this.camera);
    const hit = this.raycaster.intersectObject(this.ground)[0];
    if (hit) this.goTo({ x: hit.point.x, z: hit.point.z });
  }
  private onDown = (e: PointerEvent) => {
    this.drag = { sx: e.clientX, sy: e.clientY, lx: e.clientX, ly: e.clientY, moved: false };
    try { this.renderer.domElement.setPointerCapture(e.pointerId); } catch { /* not every pointer can be captured */ }
  };
  private onMovePtr = (e: PointerEvent) => {
    const d = this.drag;
    if (!d) return;
    if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) > 7) d.moved = true;
    if (d.moved) {
      this.yawOff += (e.clientX - d.lx) * 0.0065;
      this.setPitch(this.pitch + (e.clientY - d.ly) * 0.005);
    }
    d.lx = e.clientX; d.ly = e.clientY;
  };
  private onUp = (e: PointerEvent) => {
    const d = this.drag;
    this.drag = null;
    try { this.renderer.domElement.releasePointerCapture(e.pointerId); } catch { /* already released */ }
    if (d && !d.moved) this.tapWalk(e);
  };
  private onCancel = () => { this.drag = null; };
  private setPitch(v: number) { this.pitch = this.firstPerson ? THREE.MathUtils.clamp(v, -0.9, 0.9) : THREE.MathUtils.clamp(v, -0.5, 1.1); }

  /** A tall column of light and a bobbing arrow over a spot in town: where the delivery goes. null takes it away. */
  setBeacon(at: Pt | null) {
    if (this.disposed) return;
    if (this.beacon) {
      this.scene.remove(this.beacon);
      this.beacon.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose?.(); (Array.isArray(m.material) ? m.material : m.material ? [m.material] : []).forEach((x) => x.dispose()); });
      this.beacon = null;
    }
    if (!at) return;
    const g = new THREE.Group();
    const lightMat = new THREE.MeshBasicMaterial({ color: 0xffd44a, transparent: true, opacity: 0.3, side: THREE.DoubleSide, depthWrite: false, fog: false });
    const column = new THREE.Mesh(new THREE.CylinderGeometry(0.7, 1.1, 32, 20, 1, true), lightMat); column.position.y = 16; g.add(column);
    const arrow = new THREE.Mesh(new THREE.ConeGeometry(0.9, 1.6, 4), new THREE.MeshBasicMaterial({ color: 0xff7a1a, fog: false })); arrow.rotation.x = Math.PI; arrow.position.y = 5.2; arrow.name = "arrow"; g.add(arrow);
    const ring = new THREE.Mesh(new THREE.RingGeometry(1.5, 1.9, 32), new THREE.MeshBasicMaterial({ color: 0xffd44a, side: THREE.DoubleSide, fog: false })); ring.rotation.x = -Math.PI / 2; ring.position.y = 0.07; g.add(ring);
    g.position.set(at.x, 0, at.z);
    this.beacon = g;
    this.scene.add(g);
  }

  /**
   * Dress the lane up: the reward for the street's Showdown wins. Level 1 hangs bunting every so often, 2 doubles it, 3 adds lanterns.
   * Flags and lanterns are instanced, so even the full festival costs a handful of draw calls.
   */
  setFestival(level: number) {
    if (this.disposed || level === this.festivalLevel) return;
    this.festivalLevel = level;
    if (this.festival) {
      this.scene.remove(this.festival);
      this.festival.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose?.(); (Array.isArray(m.material) ? m.material : m.material ? [m.material] : []).forEach((x) => x.dispose()); });
      this.festival = null;
    }
    if (level <= 0) return;
    const g = new THREE.Group();
    const xs: number[] = [];
    for (let x = 20; x < STREET_LEN - 10; x += level === 1 ? 26 : 13) xs.push(x);
    const SEG = 16, y0 = 7.3, z0 = -8, z1 = 8.4;
    const colours = [0xe94f8a, 0xf6a21e, 0x4fb3a1, 0x4a9bd6, 0xe9742c, 0xf6e65e];
    const flags = new THREE.InstancedMesh(new THREE.PlaneGeometry(0.46, 0.64), new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }), xs.length * (SEG - 1));
    const lanterns = level >= 3 ? new THREE.InstancedMesh(new THREE.SphereGeometry(0.3, 8, 6), new THREE.MeshBasicMaterial({ color: 0xffd66b }), xs.length * 3) : null;
    const strings: THREE.Vector3[] = [];
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion().setFromEuler(new THREE.Euler(0, Math.PI / 2, 0)), one = new THREE.Vector3(1, 1, 1);
    let f = 0, l = 0;
    const sag = (t: number) => y0 - 1.3 * (1 - (2 * t - 1) ** 2);
    for (const x of xs) {
      for (let i = 0; i < SEG; i++) {
        const t = i / SEG, t2 = (i + 1) / SEG;
        strings.push(new THREE.Vector3(x, sag(t), z0 + (z1 - z0) * t), new THREE.Vector3(x, sag(t2), z0 + (z1 - z0) * t2));
        if (i > 0) {
          flags.setMatrixAt(f, m4.compose(new THREE.Vector3(x, sag(t) - 0.34, z0 + (z1 - z0) * t), q, one));
          flags.setColorAt(f, new THREE.Color(colours[(f + x) % colours.length | 0]));
          f++;
        }
      }
      if (lanterns) for (const t of [0.25, 0.5, 0.75]) lanterns.setMatrixAt(l++, m4.compose(new THREE.Vector3(x, sag(t) - 0.8, z0 + (z1 - z0) * t), new THREE.Quaternion(), one));
    }
    flags.count = f; flags.instanceMatrix.needsUpdate = true; if (flags.instanceColor) flags.instanceColor.needsUpdate = true;
    g.add(flags, new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(strings), new THREE.LineBasicMaterial({ color: 0x3a2a2a })));
    if (lanterns) { lanterns.count = l; lanterns.instanceMatrix.needsUpdate = true; g.add(lanterns); }
    this.festival = g;
    this.scene.add(g);
  }

  /**
   * Stand the landmarks a child has earned on the street, in order. The first call just sets them up; a later, bigger number pops the new ones in.
   * Returns the index of the newest landmark when one has just appeared, else -1.
   */
  setLandmarks(n: number): number {
    const want = Math.max(0, Math.min(LANDMARKS.length, n));
    if (this.disposed || want === this.landmarkCount) return -1;
    const first = this.landmarkCount < 0;
    this.landmarkCount = want;
    for (let i = this.landmarkObjs.length; i < want; i++) {
      const L = LANDMARKS[i], g = L.build();
      g.position.set(L.at.x, 0, L.at.z);
      if (!first && !this.opts.reducedMotion) g.scale.setScalar(0.001);
      this.scene.add(g);
      this.landmarkObjs.push({ g, born: first ? -10 : this.t });
    }
    while (this.landmarkObjs.length > want) { // fewer than before (a reset): take the extras away
      const o = this.landmarkObjs.pop()!;
      this.scene.remove(o.g);
      o.g.traverse((x) => { const m = x as THREE.Mesh; m.geometry?.dispose?.(); (Array.isArray(m.material) ? m.material : m.material ? [m.material] : []).forEach((q) => { (q as THREE.MeshBasicMaterial).map?.dispose?.(); q.dispose(); }); });
    }
    return !first && want > 0 ? want - 1 : -1;
  }
  /** Walk to a landmark that has been earned. Returns false if it is not on the street yet. */
  walkToLandmark(i: number): boolean {
    if (i < 0 || i >= this.landmarkObjs.length) return false;
    this.goTo(LANDMARKS[i].visit);
    return true;
  }
  /** Swing, spin and sway the landmarks, and let a new one grow into place with a little overshoot. */
  private stepLandmarks() {
    this.landmarkObjs.forEach((o, i) => {
      const age = this.t - o.born;
      if (age < 1.4) { const k = Math.min(1, age / 1.2), e = 1 + 2.2 * Math.pow(k - 1, 3) + 1.2 * Math.pow(k - 1, 2); o.g.scale.setScalar(Math.max(0.001, k >= 1 ? 1 : e)); } else if (o.g.scale.x !== 1) o.g.scale.setScalar(1);
      LANDMARKS[i].animate?.(o.g, this.t);
    });
  }

  position(): Pt { const p = this.avatar.position; return { x: p.x, z: p.z }; }

  /**
   * Go to a point along the streets: out of a side street to the lane, along it, and into the other. On foot, a point nobody can stand on goes to
   * the nearest pavement. On a cycle or in an auto it goes to the road, in the left-hand lane for the way you are heading.
   */
  goTo(to: Pt) {
    if (this.trip || this.act) return; // nothing to walk to while getting on or off, or on the metro
    this.pendingRide = null; // a new walk cancels a ride that was waiting for the station
    const p = this.avatar.position, m = this.wheels();
    const dest = m ? driveTarget({ x: p.x, z: p.z }, to, this.town, STREET_LEN, BODY[m].hw)
      : this.town ? nearestWalkable(to, this.town, STREET_LEN) : { x: THREE.MathUtils.clamp(to.x, -2, STREET_LEN - 4), z: THREE.MathUtils.clamp(to.z, -7.4, 7) };
    this.path = this.town ? planRoute({ x: p.x, z: p.z }, dest, this.town) : [dest];
  }

  /** Which wheels the child is on right now, or null on foot (and on the metro). */
  private wheels(): Wheels | null { return this.mode === "walk" || this.trip ? null : this.mode; }
  /** Everyone on foot who a driver must give way to: the classmates on the street, and the child when walking. */
  private people(): Pt[] {
    const out: Pt[] = [];
    for (const r of this.remotes.values()) out.push({ x: r.obj.position.x, z: r.obj.position.z });
    if (!this.wheels() && !this.trip) out.push({ x: this.avatar.position.x, z: this.avatar.position.z });
    return out;
  }
  /** Tell the browser about a rule of the road, once in a while: the same words are not repeated every frame. */
  private say(msg: string) {
    if (msg === this.sayText && this.t - this.saidAt < 4) return;
    this.sayText = msg; this.saidAt = this.t;
    this.opts.onRule?.(msg);
  }
  private roadGap(q: Pt, hw: number): number { const r = nearestRoad(q, this.town, STREET_LEN, hw); return Math.hypot(q.x - r.x, q.z - r.z); }
  /**
   * The rules of the road for a cycle or an auto, as one question: may it go from here to (nx, nz)? null if so, otherwise why not.
   * Stay on the road (never the footpath, a shop or the lake), stop at a red light or for people on the zebra, never drive through
   * another vehicle or a person. A child who has just hopped on at the kerb may move towards the road.
   */
  private wheelBlock(m: Wheels, nx: number, nz: number, people: Pt[]): string | null {
    const p = this.avatar.position, B = BODY[m], here = { x: p.x, z: p.z }, there = { x: nx, z: nz };
    if (!onRoad(there, this.town, STREET_LEN, B.hw) && (onRoad(here, this.town, STREET_LEN, B.hw) || this.roadGap(there, B.hw) >= this.roadGap(here, B.hw) - 1e-6)) return "Stay on the road. The footpath is for people.";
    if (nx !== p.x && Math.abs(nz) <= ROAD_HALF + 0.2) {
      const dir = Math.sign(nx - p.x), f0 = p.x + dir * B.front, f1 = nx + dir * B.front;
      for (const c of this.cross) if (runsRed(c, signalFor(c, this.t, people), f0, f1)) return peopleOn(c, people) ? "People are crossing. Wait for them." : "Red light. Wait for green.";
    }
    if (this.traffic) for (const r of this.traffic.riders) {
      const o = { x: r.obj.position.x, z: r.z, hl: r.half, hw: r.hw }, d1 = gapToRect(there, o);
      if (d1 < B.r && d1 <= gapToRect(here, o)) return "Keep a safe distance from the vehicle ahead.";
    }
    for (const q of people) {
      const d1 = Math.hypot(nx - q.x, nz - q.z);
      if (d1 < B.r * 0.75 + 0.7 && d1 <= Math.hypot(p.x - q.x, p.z - q.z)) return "Give way to people.";
    }
    return null;
  }

  /** Move, staying on the streets: if straight on is blocked, slide along the wall instead of stopping dead. Says whether it moved. */
  private moveBy(mx: number, mz: number): boolean {
    const p = this.avatar.position, m = this.wheels();
    if (m) {
      const people = this.people();
      let why: string | null = null;
      for (const [dx, dz] of [[mx, mz], [mx, 0], [0, mz]]) {
        if (!dx && !dz) continue;
        const w = this.wheelBlock(m, p.x + dx, p.z + dz, people);
        if (w === null) { p.x += dx; p.z += dz; return true; }
        if (why === null) why = w;
      }
      if (why) this.say(why);
      return false;
    }
    const ok = (x: number, z: number) => (this.town ? walkable({ x, z }, this.town, STREET_LEN) : x >= -2 && x <= STREET_LEN - 4 && z >= -7.4 && z <= 7);
    if (ok(p.x + mx, p.z + mz)) { p.x += mx; p.z += mz; return true; }
    if (ok(p.x + mx, p.z)) { p.x += mx; return true; }
    if (ok(p.x, p.z + mz)) { p.z += mz; return true; }
    return false;
  }

  /** How high the ground is here: zero, except on the arch of the lake bridge. */
  private groundY(x: number, z: number): number { const b = bridgeAt({ x, z }, this.town); return b ? bridgeHeight(b, x) : 0; }
  private nearJunction(x: number, r: number): boolean { return !!this.town?.streets.some((st) => Math.abs(st.x - x) < r); }

  /** Spots the browser wants to hear about: "I have reached this one". Each is reported once; setting new ones starts afresh. */
  setTargets(list: { id: string; x: number; z: number; r: number }[]) { this.targets = list; this.reached = new Set(); }
  /** Where an on-screen arrow should point: it is told the angle from straight ahead (positive is right) a few times a second. */
  setGuide(at: Pt | null) { this.guide = at; if (!at) this.opts.onBearing?.(null); }

  /** Arrows painted on the ground along a route, so the way can be followed with the eyes. null clears them. */
  setRoute(points: Pt[] | null) {
    if (this.disposed) return;
    if (this.routeMesh) { this.scene.remove(this.routeMesh); this.routeMesh.geometry.dispose(); (this.routeMesh.material as THREE.Material).dispose(); this.routeMesh = null; }
    if (!points || points.length < 2) return;
    const spots: { x: number; z: number; a: number }[] = [];
    for (let i = 0; i < points.length - 1; i++) {
      const a = points[i], b = points[i + 1], len = Math.hypot(b.x - a.x, b.z - a.z), ang = Math.atan2(-(b.z - a.z), b.x - a.x);
      for (let d = 1.4; d < len - 0.8 && spots.length < 220; d += 2.6) spots.push({ x: a.x + ((b.x - a.x) * d) / len, z: a.z + ((b.z - a.z) * d) / len, a: ang });
    }
    if (!spots.length) return;
    const shape = new THREE.Shape(); shape.moveTo(0.6, 0); shape.lineTo(-0.4, 0.55); shape.lineTo(-0.1, 0); shape.lineTo(-0.4, -0.55); shape.closePath();
    const geo = new THREE.ShapeGeometry(shape); geo.rotateX(-Math.PI / 2);
    const mesh = new THREE.InstancedMesh(geo, new THREE.MeshBasicMaterial({ color: 0xff7a1a, side: THREE.DoubleSide, transparent: true, opacity: 0.9, depthWrite: false }), spots.length);
    const m4 = new THREE.Matrix4(), one = new THREE.Vector3(1, 1, 1);
    spots.forEach((sp, i) => mesh.setMatrixAt(i, m4.compose(new THREE.Vector3(sp.x, 0.09, sp.z), new THREE.Quaternion().setFromEuler(new THREE.Euler(0, sp.a, 0)), one)));
    mesh.instanceMatrix.needsUpdate = true;
    this.routeMesh = mesh;
    this.scene.add(mesh);
  }

  /** The cross streets and the shops and homes along them, built from the town the server sends: add one there and it appears here. */
  private buildTown(town: Town) {
    const { north, south, cross_half_width: half, place_offset: off, lane_half_width: lane } = town.bounds;
    const len = south - north, midZ = (north + south) / 2, roadMat = mat(C.road);
    const dashes = new THREE.InstancedMesh(new THREE.BoxGeometry(0.18, 0.02, 2.4), new THREE.MeshBasicMaterial({ color: C.white }), town.streets.length * 24);
    const stripes = new THREE.InstancedMesh(new THREE.BoxGeometry(0.5, 0.02, 2.6), new THREE.MeshBasicMaterial({ color: C.white }), town.streets.length * 12);
    const m4 = new THREE.Matrix4();
    let nd = 0, ns = 0;
    for (const st of town.streets) {
      const road = new THREE.Mesh(new THREE.PlaneGeometry(half * 2 + 0.6, len), roadMat); road.rotation.x = -Math.PI / 2; road.position.set(st.x, 0.04, midZ); this.scene.add(road);
      for (const side of [-1, 1]) this.scene.add(box(0.4, 0.14, len, C.kerbB, st.x + side * (half + 0.5), 0, midZ));
      for (let z = north + 3; z < south - 2 && nd < dashes.count; z += 6) if (Math.abs(z) > lane + 1.5) dashes.setMatrixAt(nd++, m4.makeTranslation(st.x, 0.06, z));
      for (const zz of [-(lane + 2.4), lane + 2.4]) for (let i = 0; i < 6; i++) stripes.setMatrixAt(ns++, m4.makeTranslation(st.x - 2.6 + i * 1.04, 0.06, zz)); // a zebra across each side street's mouth
      [[st.x + 4.7, -(lane + 0.8), -Math.PI / 2], [st.x - 4.7, lane + 1.1, Math.PI / 2]].forEach(([sx, sz, rot]) => { // the street's name on a post at two corners
        this.scene.add(box(0.12, 3.1, 0.12, 0x4a3f55, sx, 0, sz));
        const board = new THREE.Mesh(new THREE.PlaneGeometry(3.0, 0.66), new THREE.MeshBasicMaterial({ map: signTex(st.name.toUpperCase(), "#2f6fb3", "#fff"), side: THREE.DoubleSide }));
        board.rotation.y = rot; board.position.set(sx, 3.3, sz); this.scene.add(board);
      });
    }
    for (const b of town.bridges ?? []) this.scene.add(lakeBridge(b));
    dashes.count = nd; dashes.instanceMatrix.needsUpdate = true; stripes.count = ns; stripes.instanceMatrix.needsUpdate = true;
    this.scene.add(dashes, stripes);
    const cols = [C.peach, C.mint, C.butter, C.sky2, C.pink, C.lilac];
    for (const p of town.places) {
      const st = town.streets.find((x) => x.id === p.street);
      if (!st || (p.side !== "west" && p.side !== "east")) continue;
      const west = p.side === "west", home = p.kind === "home", h = home ? 5.5 : 7 + (hash(p.id) % 3), bx = st.x + (west ? -off : off);
      const b = building(10.6, h, home ? 0xf2e6d0 : cols[hash(p.id) % cols.length], bx, p.z, home ? undefined : p.name);
      b.rotation.y = west ? Math.PI / 2 : -Math.PI / 2; // the front faces the street
      this.scene.add(b);
      const label = labelSprite(p.emoji, p.name.length > 22 ? `${p.name.slice(0, 21)}…` : p.name); label.position.set(bx, h + 2.4, p.z); this.scene.add(label);
    }
  }

  /** Hold-to-turn buttons: -1 turns right, 1 turns left, 0 stops. */
  setTurn(dir: number) { this.turn = dir; }
  /** Stand still and look around from the child's own eyes (true), or back to the view from behind (false). */
  setLookAround(on: boolean) { this.firstPerson = on; this.pitch = 0; this.avatar.visible = !on; this.ring.visible = !on; if (on) this.path = []; }
  toggleLookAround(): boolean { this.setLookAround(!this.firstPerson); return this.firstPerson; }
  /** Straighten the view again, keeping the current mode. */
  resetView() { this.yawOff = 0; this.pitch = 0; }

  setPad(dx: number, dz: number) { this.pad = { dx, dz }; if (dx || dz) { this.path = []; this.pendingRide = null; } }
  walkToFriend(id: string) {
    const f = this.friends.find((x) => x.f.id === id);
    if (f) this.goTo({ x: toWorldX(f.f.x) - 2.2, z: FRIEND_Z + 2.6 });
  }
  /** Walk to a classmate on the street, by their made-up nickname, and stop beside them. Returns false if they are not here right now. */
  walkToPlayer(nick: string): boolean {
    for (const r of this.remotes.values()) {
      if (r.nick !== nick) continue;
      const to = nearestWalkable({ x: r.obj.position.x - 2, z: r.obj.position.z }, this.town as Town, STREET_LEN);
      this.goTo(this.town ? to : { x: r.obj.position.x - 2, z: r.obj.position.z });
      return true;
    }
    return false;
  }
  /** Walk to a place that is not a friend (the market stall). */
  walkToPlace(id: string) {
    const pl = this.places.find((x) => x.p.id === id);
    if (pl) this.goTo({ x: pl.wx - 1.8, z: FRIEND_Z + 3.2 });
  }
  /** Walk along the lane to a position (0-280): the street jump buttons. The camera follows. */
  walkToStreetX(x: number) { this.goTo({ x: toWorldX(x), z: 1.5 }); }
  // ─── getting about: a bicycle, an auto, the metro ─────────────────────────
  getMode(): RideMode { return this.mode; }
  /**
   * Choose how to get about. Going from one to another is not a switch: the child gets off what they are on, the vehicle leaves, and then they get on
   * the next one (an auto pulls in at the kerb, the child steps up and sits). Asking again while that happens just changes what they end up on.
   */
  setMode(m: RideMode) {
    if (this.disposed || this.trip) return;
    this.want = m;
    if (this.opts.reducedMotion) { if (m !== this.mode) this.setModeNow(m); return; }
    this.plan();
  }
  /** The next step towards `want`, once nothing else is going on. */
  private plan() {
    if (this.disposed || this.act || this.trip) return;
    if (this.mode !== this.want) { if (this.mode !== "walk") this.startAlight(); else this.startBoard(this.want as Wheels); return; }
    if (this.rideAfter !== null) { const to = this.rideAfter; this.rideAfter = null; this.rideMetro(to); }
  }
  /** No ceremony (reduced motion, or Escape): the vehicle appears under the child, or goes. */
  private setModeNow(m: RideMode) {
    this.act = null;
    if (this.mount) { this.dropObject(this.mount); this.mount = null; }
    this.mode = m; this.want = m;
    if (m !== "walk") {
      this.mount = m === "cycle" ? bicycle() : autoRickshaw(); this.scene.add(this.mount);
      const p = this.avatar.position;
      if (!onRoad({ x: p.x, z: p.z }, this.town, STREET_LEN, BODY[m].hw)) this.goTo({ x: p.x, z: p.z }); // hop on at the kerb: wheels belong on the road
    }
  }
  private dropObject(o: THREE.Object3D) {
    this.scene.remove(o);
    o.traverse((x) => { const mm = x as THREE.Mesh; mm.geometry?.dispose?.(); (Array.isArray(mm.material) ? mm.material : mm.material ? [mm.material] : []).forEach((q) => { (q as THREE.MeshBasicMaterial).map?.dispose?.(); q.dispose(); }); });
  }
  private yawTo(target: number, dt: number, rate = 12) {
    let d = target - this.yaw; d = Math.atan2(Math.sin(d), Math.cos(d)); this.yaw += d * Math.min(1, dt * rate);
    this.avatar.rotation.y = this.yaw;
  }

  /** Getting on: the vehicle comes to the kerb, the child walks up to it, turns, hops up and sits. */
  private startBoard(m: Wheels) {
    const p = this.avatar.position, B = BODY[m], here: Pt = { x: p.x, z: p.z };
    const R = nearestRoad(here, this.town, STREET_LEN, B.hw);
    const lane = Math.abs(R.z) <= ROAD_HALF - B.hw;
    const east = Math.abs(p.z) > ROAD_HALF ? p.z < 0 : Math.sin(this.yaw) >= 0; // from the north footpath the lane runs east; from the south, west
    const S: Pt = lane ? { x: R.x, z: laneFor(east ? 1 : -1) } : R;
    const yawGo = lane ? (east ? Math.PI / 2 : -Math.PI / 2) : this.yaw;
    if (this.traffic?.riders.some((r) => gapToRect(S, { x: r.obj.position.x, z: r.z, hl: r.half, hw: r.hw }) < B.r + (m === "auto" ? 1.5 : 0))) {
      this.waitSince ??= this.t;
      if (this.t - this.waitSince > 5) { this.waitSince = null; this.say("The road is busy. Try again in a moment."); this.want = this.mode; this.opts.onMode?.(this.mode); return; }
      this.say("Waiting for the road to clear…"); this.retryAt = this.t + 0.3; // stand at the kerb until there is a gap
      return;
    }
    this.waitSince = null;
    const L = { x: Math.cos(yawGo), z: -Math.sin(yawGo) }; // the kerb side: left of the way the vehicle faces
    const E: Pt = { x: S.x + L.x * (B.hw + 0.55), z: S.z + L.z * (B.hw + 0.55) };
    const hd = { x: Math.sin(yawGo), z: Math.cos(yawGo) };
    const off = m === "auto" ? AHEAD.auto - 15 : AHEAD.cycle; // an auto pulls in from behind; a cycle is just wheeled up
    this.mount = m === "cycle" ? bicycle() : autoRickshaw();
    this.mount.position.set(S.x + hd.x * off, 0, S.z + hd.z * off); this.mount.rotation.y = yawGo - Math.PI / 2;
    if (m === "cycle") this.mount.scale.setScalar(0.01);
    this.scene.add(this.mount);
    this.path = []; this.pendingRide = null;
    this.act = { k: "board", m, t: 0, p0: here, S, E, yawGo, face: Math.atan2(-L.x, -L.z), walkT: Math.max(0.35, Math.min(3, Math.hypot(E.x - p.x, E.z - p.z) / 5.5)), driveT: m === "auto" ? 1.4 : 0.5, hopT: m === "auto" ? 0.95 : 0.8 };
  }
  private stepBoard(A: BoardAct, dt: number) {
    A.t += dt;
    const p = this.avatar.position, t = A.t, m = this.mount, hdx = Math.sin(A.yawGo), hdz = Math.cos(A.yawGo), ah = AHEAD[A.m];
    const fin = { x: A.S.x + hdx * ah, z: A.S.z + hdz * ah };
    const dv = Math.min(1, t / A.driveT), ease = 1 - (1 - dv) ** 3;
    if (m) {
      if (A.m === "auto") m.position.set(lerp(fin.x - hdx * 15, fin.x, ease), 0, lerp(fin.z - hdz * 15, fin.z, ease)); // rolls in from 15 behind and eases to a stop
      else { m.position.set(fin.x, 0, fin.z); m.scale.setScalar(0.6 + 0.4 * ease); m.visible = dv > 0.03; }
    }
    const t1 = Math.max(A.walkT, A.driveT), seatY = SEAT[A.m];
    if (t < A.walkT) { // walk up to the kerb side of the vehicle
      const u = t / A.walkT;
      p.set(lerp(A.p0.x, A.E.x, u), 0, lerp(A.p0.z, A.E.z, u));
      const dx = A.E.x - A.p0.x, dz = A.E.z - A.p0.z;
      if (Math.hypot(dx, dz) > 0.1) this.yawTo(Math.atan2(dx, dz), dt, 10);
      this.pz = { walk: this.t * 11, amp: 0.6 };
    } else if (t < t1) { // wait for it to stop, and turn to face it
      p.set(A.E.x, 0, A.E.z); this.yawTo(A.face, dt, 10); this.pz = { walk: 0, amp: 0 };
    } else { // hop up
      const u = Math.min(1, (t - t1) / A.hopT), e = smooth(u);
      p.set(lerp(A.E.x, A.S.x, e), seatY * e + Math.sin(Math.PI * u) * 0.32, lerp(A.E.z, A.S.z, e));
      this.yaw = lerpAngle(A.face, A.yawGo, smooth(u * 1.3)); this.avatar.rotation.y = this.yaw;
      this.pz = A.m === "auto" ? { sit: smooth(u * 1.1), lap: smooth((u - 0.4) * 2) } : u < 0.45 ? { walk: 0, amp: 0 } : { pedal: this.pedal, hands: smooth((u - 0.45) * 2) };
      if (m) m.position.y = -0.06 * Math.sin(Math.PI * u); // the springs take the weight
      if (u >= 1) this.endBoard(A);
    }
  }
  private endBoard(A: BoardAct) {
    const p = this.avatar.position;
    this.mode = A.m; this.act = null;
    p.set(A.S.x, SEAT[A.m], A.S.z); this.yaw = A.yawGo; this.avatar.rotation.y = this.yaw;
    if (this.mount) { this.mount.position.y = 0; this.mount.scale.setScalar(1); this.mount.visible = true; }
    this.plan();
  }

  /** Getting off: stand, turn to the kerb, step down. The auto drives off; the cycle is left at the kerb and is gone a moment later. */
  private startAlight() {
    const m = this.mode as Wheels, B = BODY[m], p = this.avatar.position;
    const onBand = Math.abs(p.z) <= ROAD_HALF + 0.1 && !inJunction(p.x, this.town);
    const side = onBand ? { x: 0, z: p.z <= 0 ? -1 : 1 } : { x: Math.cos(this.yaw), z: -Math.sin(this.yaw) }; // towards the nearest footpath, else the left
    let D: Pt = onBand ? { x: p.x, z: side.z * Math.max(Math.abs(p.z) + B.hw + 0.7, 4.9) } : { x: p.x + side.x * (B.hw + 0.9), z: p.z + side.z * (B.hw + 0.9) };
    if (this.town) D = nearestWalkable(D, this.town, STREET_LEN);
    this.path = [];
    this.act = { k: "alight", m, t: 0, p0: { x: p.x, z: p.z }, D, face: Math.atan2(side.x, side.z), mountYaw: this.yaw };
  }
  private stepAlight(A: AlightAct, dt: number) {
    A.t += dt;
    const p = this.avatar.position, seatY = SEAT[A.m], stand = 0.4, hop = 0.85;
    if (A.t < stand) { // sit up and turn towards the kerb
      const u = smooth(A.t / stand);
      this.yawTo(A.face, dt, 9);
      this.pz = A.m === "auto" ? { sit: 1 - u, lap: 1 - u } : { pedal: this.pedal, hands: 1 - u };
    } else {
      const u = Math.min(1, (A.t - stand) / hop), e = smooth(u);
      p.set(lerp(A.p0.x, A.D.x, e), seatY * (1 - e) + Math.sin(Math.PI * u) * 0.3, lerp(A.p0.z, A.D.z, e));
      this.yawTo(A.face, dt, 12);
      this.pz = { walk: 0, amp: 0 };
      if (u >= 1) this.endAlight(A);
    }
  }
  private endAlight(A: AlightAct) {
    const p = this.avatar.position;
    this.mode = "walk"; this.act = null;
    p.set(A.D.x, 0, A.D.z);
    if (this.mount) { this.leaving.push({ obj: this.mount, kind: A.m, t: 0, dx: Math.sin(A.mountYaw), dz: Math.cos(A.mountYaw) }); this.mount = null; }
    this.plan();
  }
  /** Escape, or a new request that cannot wait: finish whatever getting on or off is happening, at once. */
  private skipAct() {
    const A = this.act;
    if (!A) return;
    if (A.k === "board") this.endBoard(A); else this.endAlight(A);
  }

  /** The stations, in street order, for the browser's menu. */
  metroStops(): MetroStop[] { return this.stops; }
  /** Which station is nearest to where the child is standing. */
  nearestStop(): number { const x = this.avatar.position.x; return this.stops.reduce((b, s, i) => (Math.abs(s.x - x) < Math.abs(this.stops[b].x - x) ? i : b), 0); }
  /** Ride the metro to station `to`: get off a cycle or auto, walk to the nearest station, and the trip begins there. */
  rideMetro(to: number) {
    if (this.disposed || this.trip || !this.stops[to]) return;
    const from = this.nearestStop();
    if (from === to && Math.abs(this.stops[from].x - this.avatar.position.x) < 12) return; // already here
    if (this.mode !== "walk" && this.opts.reducedMotion) { this.setModeNow("walk"); this.opts.onMode?.("walk"); }
    else if (this.mode !== "walk" || this.act) { // the cycle or auto is left at the kerb first: the station is on the footpath
      this.rideAfter = to; this.want = "walk"; this.opts.onMode?.("walk"); this.plan();
      return;
    }
    this.pendingRide = to;
    this.goTo({ x: this.stops[from].x, z: -4.6 });
    this.pendingRide = to; // goTo clears a waiting ride, so set it again after the walk is planned
  }
  private boardIfAtStation() {
    const to = this.pendingRide;
    if (to === null) return;
    this.pendingRide = null;
    const from = this.stops[this.nearestStop()];
    if (!this.stops[to] || Math.abs(from.x - this.avatar.position.x) > 12) return; // the walk did not get there: forget it
    this.startTrip(to);
  }

  /** Where things are in a trip, in train terms: the doors, and the seat the child takes. */
  private tl(x: number, z: number, y = FLOOR_Y): THREE.Vector3 {
    const tr = this.trip!.train!; tr.updateMatrixWorld(true);
    return tr.localToWorld(new THREE.Vector3(x, y, z));
  }
  private startTrip(to: number) {
    const from = this.nearestStop(), s1 = this.stops[from], s2 = this.stops[to], dir: 1 | -1 = s2.x >= s1.x ? 1 : -1;
    this.path = [];
    const T: Trip = { stage: "enter", t: 0, w: 0, from, to, dir, x1: s1.x - dir * DOOR_X, x2: s2.x - dir * DOOR_X, train: null, pts: [], hide: false, p3: new THREE.Vector3(), run: 3 };
    this.trip = T;
    this.ring.visible = false;
    if (this.opts.reducedMotion) { T.stage = "quick"; T.hide = true; this.opts.onRide?.({ to: s2.name, kn: s2.kn, from: s1.name }); return; }
    T.pts = [new THREE.Vector3(s1.x, 0, -8.6), new THREE.Vector3(s1.x, 0, -10.4), new THREE.Vector3(s1.x, STAIR_TOP, -11.7)]; // through the gates and up the steps
  }
  private beginAscend() {
    const T = this.trip!, c = metroTrain(2);
    c.position.set(T.x1 - T.dir * 85, METRO_Y, METRO_Z); c.rotation.y = T.dir > 0 ? 0 : Math.PI;
    this.scene.add(c); T.train = c; T.hide = true;
    if (this.traffic) this.traffic.metro.visible = false; // one train on the track at a time
    this.opts.onRide?.({ to: this.stops[T.to].name, kn: this.stops[T.to].kn, from: this.stops[T.from].name });
  }
  /** Walk the avatar along trip.pts at `speed`. True when there is nowhere left to walk. */
  private tripWalk(dt: number, speed: number): boolean {
    const T = this.trip!, p = this.avatar.position, q = T.pts[0];
    if (!q) { this.pz = { walk: 0, amp: 0 }; return true; }
    const dx = q.x - p.x, dz = q.z - p.z, d = Math.hypot(dx, dz), step = speed * dt;
    if (d > 0.05) this.yawTo(Math.atan2(dx, dz), dt, 10);
    if (d <= step) { p.copy(q); T.pts.shift(); } else { const f = step / d; p.x += dx * f; p.z += dz * f; p.y += (q.y - p.y) * f; }
    this.pz = { walk: this.t * 11, amp: 0.6 };
    return T.pts.length === 0;
  }
  private seated() {
    const T = this.trip!, p = this.avatar.position;
    p.copy(this.tl(SEAT_X, -T.dir * SEAT_Z, FLOOR_Y + 0.05));
    this.yaw = 0; this.avatar.rotation.y = 0; this.pz = { sit: 1, lap: 1 };
  }
  private stageShown: string | null = null;
  /** Tell the page what the ride is doing, only when it changes. */
  private reportStage() {
    const a = this.act;
    const text = this.trip ? STAGE_TEXT[this.trip.stage] : a ? (a.k === "board" ? (a.m === "auto" ? "Getting into the auto" : "Getting on the cycle") : a.m === "auto" ? "Getting out of the auto" : "Getting off the cycle") : this.waitSince !== null ? "Waiting for the road to clear" : null;
    if (text !== this.stageShown) { this.stageShown = text; this.opts.onStage?.(text); }
  }
  private stepTrip(dt: number) {
    const T = this.trip!, p = this.avatar.position;
    T.t += dt;
    this.avatar.visible = !T.hide && !this.firstPerson; this.ring.visible = false;
    const go = (s: Stage) => { T.stage = s; T.t = 0; T.w = 0; };
    const s1 = this.stops[T.from], s2 = this.stops[T.to], sd = T.dir, tr = T.train;
    switch (T.stage) {
      case "quick": if (T.t >= 0.4) this.endTrip(); break;
      case "enter": if (this.tripWalk(dt, 4.6)) { this.beginAscend(); go("ascend"); } break; // gates, then the steps; then the lift up to the platform
      case "ascend": { // the camera rises with the child to the viaduct while the train pulls in
        const k = smooth(T.t / 3.4), v = Math.min(1, T.t / 3.2);
        this.rideLift = METRO_Y * k;
        p.set(lerp(s1.x, s1.x + STAIR_DX, k), PLAT_TOP * k, lerp(-11.7, STAIR_Z, k));
        tr!.position.x = T.x1 - T.dir * 85 * (1 - v) ** 3;
        if (T.t >= 3.4) { T.hide = false; p.set(s1.x + STAIR_DX, PLAT_TOP, STAIR_Z); T.pts = [new THREE.Vector3(s1.x + 6.6, PLAT_TOP, -47.9), new THREE.Vector3(s1.x, PLAT_TOP, PLAT_ZW)]; go("wait"); }
        break;
      }
      case "wait": // out of the stair head, along the platform, to the door; face the train
        if (this.tripWalk(dt, 4.4)) { this.yawTo(Math.PI, dt, 8); T.w += dt; if (T.w > 0.5) go("open"); }
        break;
      case "open": {
        const k = smooth(T.t / 0.9); setDoors(tr!, sd, k); setGhost(tr!, k); this.pz = { walk: 0, amp: 0 };
        if (T.t >= 0.9) { T.pts = [this.tl(DOOR_X, sd * 2.0), this.tl(DOOR_X, sd * 0.4), this.tl(SEAT_X, -sd * 0.5)]; go("board"); }
        break;
      }
      case "board": if (this.tripWalk(dt, 3.4)) { T.p3.copy(p); go("sit"); } break; // through the door and along the aisle to the seat
      case "sit": { // turn round, back up to the bench and sit
        this.yawTo(0, dt, 7);
        const k = smooth((T.t - 0.45) / 0.9);
        p.lerpVectors(T.p3, this.tl(SEAT_X, -sd * SEAT_Z, FLOOR_Y + 0.05), k);
        this.pz = { sit: k, lap: smooth((T.t - 0.9) / 0.5) };
        if (T.t >= 1.5) go("close");
        break;
      }
      case "close": {
        setDoors(tr!, sd, 1 - smooth(T.t / 0.9)); this.seated();
        if (T.t >= 0.9) { T.run = Math.max(2.8, Math.abs(s2.x - s1.x) / METRO_SPEED + 1.6); go("ride"); }
        break;
      }
      case "ride": {
        const e = smooth(T.t / T.run);
        tr!.position.x = lerp(T.x1, T.x2, e); this.seated();
        if (T.t >= T.run) { this.opts.onRide?.({ to: s2.name, kn: s2.kn, from: s1.name, arrived: true }); go("arrive"); }
        break;
      }
      case "arrive": {
        setDoors(tr!, sd, smooth(T.t / 0.9)); this.seated();
        if (T.t >= 1.1) { T.p3.copy(this.tl(SEAT_X, -sd * 0.5)); go("stand"); }
        break;
      }
      case "stand": { // get up and look at the door
        const k = smooth(T.t / 0.9), seat = this.tl(SEAT_X, -sd * SEAT_Z, FLOOR_Y + 0.05), door = this.tl(DOOR_X, sd * 0.4);
        p.lerpVectors(T.p3, seat, 1 - k);
        this.yawTo(Math.atan2(door.x - T.p3.x, door.z - T.p3.z), dt, 8);
        this.pz = { sit: 1 - k, lap: 1 - k };
        if (T.t >= 0.9) { T.pts = [this.tl(DOOR_X, sd * 0.4), this.tl(DOOR_X, sd * 2.0), new THREE.Vector3(s2.x, PLAT_TOP, PLAT_ZW), new THREE.Vector3(s2.x + 6.6, PLAT_TOP, -47.9), new THREE.Vector3(s2.x + STAIR_DX, PLAT_TOP, STAIR_Z)]; go("exit"); }
        break;
      }
      case "exit": // out through the door, along the platform to the stair head. Then the doors close behind them and the train goes.
        if (this.tripWalk(dt, 3.6)) { T.hide = true; this.departing.push({ obj: tr!, dir: T.dir, t: 0 }); T.train = null; go("descend"); }
        break;
      case "descend": {
        const k = smooth(T.t / 3.0);
        this.rideLift = METRO_Y * (1 - k);
        p.set(lerp(s2.x + STAIR_DX, s2.x, k), lerp(PLAT_TOP, STAIR_TOP, k), lerp(STAIR_Z, -11.7, k));
        if (T.t >= 3.0) { T.hide = false; this.rideLift = 0; T.pts = [new THREE.Vector3(s2.x, 0, -10.4), new THREE.Vector3(s2.x, 0, -8.6), new THREE.Vector3(s2.x, 0, -4.6)]; go("out"); }
        break;
      }
      case "out": if (this.tripWalk(dt, 4.6)) this.endTrip(); break; // down the steps and out through the gates
    }
  }
  private endTrip() {
    const T = this.trip;
    if (!T) return;
    this.trip = null; this.rideLift = 0;
    if (T.train) { this.dropObject(T.train); T.train = null; }
    const q = this.stops[T.to];
    this.avatar.position.set(q.x, 0, -4.6);
    this.avatar.visible = !this.firstPerson; this.ring.visible = !this.firstPerson;
    this.restoreAmbient();
    this.opts.onRide?.(null);
    this.plan();
  }
  private restoreAmbient() { if (this.traffic && !this.trip && !this.departing.length) this.traffic.metro.visible = true; }
  /** Escape or the Skip button: finish the trip now and stand at the station. */
  skipTrip() {
    const T = this.trip;
    if (!T) { this.skipAct(); return; }
    for (const d of this.departing) this.dropObject(d.obj);
    this.departing = [];
    this.endTrip();
    this.snapCamera();
  }
  /** Trains that have let the child off: doors close, the glass clears, and they pull away. */
  private stepDeparting(dt: number) {
    for (const d of [...this.departing]) {
      d.t += dt;
      setDoors(d.obj, d.dir, 1 - smooth(d.t / 0.9)); setGhost(d.obj, 1 - smooth((d.t - 0.4) / 0.8));
      if (d.t > 1.4) d.obj.position.x += d.dir * Math.min(34, (d.t - 1.4) * 16) * dt;
      if (d.t > 7.5) { this.dropObject(d.obj); this.departing = this.departing.filter((x) => x !== d); this.restoreAmbient(); }
    }
  }
  /** Vehicles the child has got off: an auto drives away, a cycle is left standing and then wheeled away. */
  private stepLeaving(dt: number) {
    for (const l of [...this.leaving]) {
      l.t += dt;
      if (l.kind === "auto") {
        const v = Math.min(8, l.t * 4);
        l.obj.position.x += l.dx * v * dt; l.obj.position.z += l.dz * v * dt;
        if (l.t > 3.2) { this.dropObject(l.obj); this.leaving = this.leaving.filter((x) => x !== l); }
      } else if (l.t > 1.2) {
        l.obj.scale.setScalar(Math.max(0.001, 1 - (l.t - 1.2) / 0.4));
        if (l.t > 1.6) { this.dropObject(l.obj); this.leaving = this.leaving.filter((x) => x !== l); }
      }
    }
  }
  setVisibleToOthers(v: boolean) { this.visible = v; this.applyVisibility(); }

  /** The classmates to show right now (the server sends the whole visible list each time). Others are removed. */
  setPlayers(list: RemotePlayer[]) {
    if (this.disposed) return;
    const keep = new Set(list.map((p) => p.id));
    for (const [id, r] of this.remotes) {
      if (keep.has(id)) continue;
      this.scene.remove(r.obj);
      r.obj.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose?.(); (Array.isArray(m.material) ? m.material : m.material ? [m.material] : []).forEach((x) => { (x as THREE.SpriteMaterial).map?.dispose?.(); x.dispose(); }); });
      this.remotes.delete(id);
    }
    for (const p of list) {
      let r = this.remotes.get(p.id);
      if (!r) {
        const obj = person(colourFor(p.avatar), 1, 0x2a2018, 0xd9a47e);
        const label = classmateLabel(p.nick, !!p.buddy); label.position.set(0, 3.5, 0); obj.add(label);
        obj.position.set(p.x, 0, p.z);
        this.scene.add(obj);
        r = { obj, tx: p.x, tz: p.z, buddy: !!p.buddy, label, nick: p.nick };
        this.remotes.set(p.id, r);
      } else if (r.buddy !== !!p.buddy) {  // a pair was made or ended while both are on the street: swap the label
        r.obj.remove(r.label);
        (r.label.material as THREE.SpriteMaterial).map?.dispose(); r.label.material.dispose();
        r.label = classmateLabel(p.nick, !!p.buddy); r.label.position.set(0, 3.5, 0); r.obj.add(r.label);
        r.buddy = !!p.buddy;
      }
      r.tx = p.x; r.tz = p.z;
    }
  }
  /** A signal bubble over a classmate's head (their connection id) or over your own ("me"). It floats up a little and fades after a few seconds. */
  showSignal(who: string, emoji: string) {
    if (this.disposed) return;
    const parent = who === "me" ? this.avatar : this.remotes.get(who)?.obj;
    if (!parent) return;
    for (const b of this.bubbles.filter((x) => x.parent === parent)) this.dropBubble(b);
    const t = canvasTex(160, 160, (g) => {
      g.fillStyle = "rgba(255,255,255,0.96)"; g.beginPath(); g.arc(80, 80, 72, 0, Math.PI * 2); g.fill();
      g.strokeStyle = "#7a4e0a"; g.lineWidth = 6; g.stroke();
      g.font = "84px system-ui, 'Apple Color Emoji', 'Segoe UI Emoji', sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(emoji, 80, 88);
    });
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false, depthTest: false }));
    const y = who === "me" ? 3.3 : 4.9;
    s.scale.set(1.7, 1.7, 1); s.position.set(0, y, 0); s.renderOrder = 10;
    parent.add(s);
    this.bubbles.push({ s, parent, t0: this.t, y });
  }
  private dropBubble(b: { s: THREE.Sprite; parent: THREE.Object3D }) {
    b.parent.remove(b.s);
    (b.s.material as THREE.SpriteMaterial).map?.dispose(); b.s.material.dispose();
    this.bubbles = this.bubbles.filter((x) => x.s !== b.s);
  }
  private applyVisibility() {
    this.avatar.traverse((o) => {
      const m = (o as THREE.Mesh).material as THREE.MeshLambertMaterial | undefined;
      if (m) { m.transparent = true; m.opacity = this.visible ? 1 : 0.28; m.depthWrite = this.visible; }
    });
    (this.ring.material as THREE.MeshBasicMaterial).opacity = this.visible ? 0 : 0.8;
    (this.ring.material as THREE.MeshBasicMaterial).transparent = true;
  }

  // ─── loop ─────────────────────────────────────────────────────────────────
  private resize() {
    const w = this.host.clientWidth || 800, h = this.host.clientHeight || 500;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }
  private snapCamera() {
    const p = this.avatar.position;
    this.camera.position.set(p.x - 8, 6.2, p.z + 10);
    this.lookAt.set(p.x + 3, 1.3, p.z - 2);
    this.camera.lookAt(this.lookAt);
  }
  private loop = (now: number) => {
    if (this.disposed) return;
    const dt = Math.min(0.05, (now - this.last) / 1000 || 0.016);
    this.last = now; this.t += dt;
    this.step(dt);
    this.renderer.render(this.scene, this.camera);
    this.raf = requestAnimationFrame(this.loop);
  };
  private step(dt: number) {
    this.pz = null;
    if (this.landmarkObjs.length) this.stepLandmarks();
    if (this.retryAt && this.t >= this.retryAt) { this.retryAt = 0; this.plan(); }
    const riding = this.trip !== null || this.act !== null; // getting on or off, or on the metro: the child cannot be steered
    this.reportStage();
    if (this.trip) this.stepTrip(dt);
    else if (this.act) { if (this.act.k === "board") this.stepBoard(this.act, dt); else this.stepAlight(this.act, dt); }
    else if (this.pendingRide !== null && !this.path.length && !this.pad.dx && !this.pad.dz) this.boardIfAtStation();
    const ix = riding ? 0 : this.pad.dx + (this.keys.has("arrowright") || this.keys.has("d") ? 1 : 0) - (this.keys.has("arrowleft") || this.keys.has("a") ? 1 : 0);
    const iz = riding ? 0 : this.pad.dz + (this.keys.has("arrowdown") || this.keys.has("s") ? 1 : 0) - (this.keys.has("arrowup") || this.keys.has("w") ? 1 : 0);
    const p = this.avatar.position, px0 = p.x, pz0 = p.z;
    // turning the view: q/e or the on-screen buttons, and z/x tilt it
    const spin = this.turn + (this.keys.has("q") ? 1 : 0) - (this.keys.has("e") ? 1 : 0);
    if (spin) this.yawOff += spin * 1.9 * dt;
    const tilt = (this.keys.has("z") ? 1 : 0) - (this.keys.has("x") ? 1 : 0);
    if (tilt) this.setPitch(this.pitch + tilt * 1.2 * dt);
    const cy = Math.cos(this.yawOff), sy = Math.sin(this.yawOff);
    const rot = (x: number, z: number): [number, number] => [x * cy + z * sy, -x * sy + z * cy]; // the same turn the camera makes
    // Keys move relative to the view, so "up" is always away from you however you have turned. With the view straight they are the old world directions.
    let dx = 0, dz = 0, pathLeft = Infinity; // pathLeft: never step past the next waypoint
    if (ix || iz) {
      if (this.firstPerson) {
        const f = rot(11, -12), n = Math.hypot(f[0], f[1]);
        const fx = f[0] / n, fz = f[1] / n; // forward; right is (-fz, fx)
        dx = -fz * ix + fx * -iz; dz = fx * ix + fz * -iz;
      } else [dx, dz] = rot(ix, iz);
    } else if (this.path.length && !riding) {
      const q = this.path[0], vx = q.x - p.x, vz = q.z - p.z, d = Math.hypot(vx, vz);
      if (d < (this.wheels() && this.path.length > 1 ? 0.9 : 0.3)) this.path.shift(); else { dx = vx / d; dz = vz / d; pathLeft = d; }
    }
    const moving = !riding && Math.abs(dx) + Math.abs(dz) > 0.05;
    const wheels = this.wheels();
    if (moving) {
      const len = Math.hypot(dx, dz) || 1;
      // slow down near a zebra crossing, as a driver should
      const slowZone = !!wheels && Math.abs(p.z) <= ROAD_HALF && this.cross.some((c) => p.x > c.x0 - 7.5 && p.x < c.x1 + 2);
      if (slowZone && !this.inSlow) this.say("Slow down near the crossing.");
      this.inSlow = slowZone;
      const onB = !!wheels && onBridge({ x: p.x, z: p.z }, this.town);
      if (onB && !this.onBridgeNow) this.say("Go slowly on the bridge. People are walking here.");
      this.onBridgeNow = onB;
      const v = SPEEDS[this.mode] * (slowZone ? 0.7 : 1) * (onB ? 0.55 : 1);
      const sp = Math.min(v * dt, pathLeft);
      const moved = this.moveBy((dx / len) * sp, (dz / len) * sp);
      this.stuck = !moved && this.path.length ? this.stuck + dt : 0;
      if (this.stuck > 6) { this.path = []; this.stuck = 0; } // a way that stays blocked is given up
      // keep left: along the lane, a vehicle drifts into the left-hand lane for the way it is going, unless the child is steering across
      if (wheels && !iz && Math.abs(p.z) <= ROAD_HALF && !inJunction(p.x, this.town) && Math.abs(dx) > Math.abs(dz) * 1.5) {
        const err = laneFor(dx) - p.z;
        if (Math.abs(err) > 0.05) {
          const stepZ = Math.sign(err) * Math.min(Math.abs(err), 3.2 * dt);
          if (!this.wheelBlock(wheels, p.x, p.z + stepZ, this.people())) p.z += stepZ;
          if (Math.abs(err) > 1.2) this.say("Keep left.");
        }
      }
      const want = Math.atan2(dx, dz);
      let d = want - this.yaw; d = Math.atan2(Math.sin(d), Math.cos(d)); this.yaw += d * Math.min(1, dt * 12);
      this.avatar.rotation.y = this.yaw;
    }
    const bob = moving && !this.opts.reducedMotion ? Math.abs(Math.sin(this.t * 11)) * (this.mode === "walk" ? 0.12 : 0.03) : 0;
    const gy = this.trip ? 0 : this.groundY(p.x, p.z); // up the arch of the lake bridge
    if (!riding) this.avatar.position.y = (this.visible ? bob : 0.15 + Math.sin(this.t * 2.2) * 0.08) + SEAT[this.mode] + gy; // a ghost floats
    else if (this.act) p.y += gy;
    this.ring.position.set(p.x, 0.06, p.z);
    const dist = Math.hypot(p.x - px0, p.z - pz0);
    if (this.mode === "cycle" && !this.act) { this.pedal += dist * 3.4; this.roll += dist / 0.57; } // the cranks and wheels turn with the distance covered
    if (this.mount && !this.act) { // the bicycle or auto sits under the child, and the auto sits a little ahead so the child is on its back seat
      const ahead = AHEAD[this.mode];
      this.mount.position.set(p.x + Math.sin(this.yaw) * ahead, bob * 0.5 + gy, p.z + Math.cos(this.yaw) * ahead);
      this.mount.rotation.y = this.yaw - Math.PI / 2;
      this.mount.visible = !this.firstPerson;
    }
    if (this.mount && this.act) this.mount.position.y += gy;
    const bike = this.mount?.userData.bike as Bike | undefined;
    if (bike) { bike.crank.rotation.z = Math.PI * 1.5 - this.pedal; for (const w of bike.wheels) w.rotation.z = -this.roll; }
    if (!this.pz) this.pz = this.mode === "auto" ? { sit: 1, lap: 1 } : this.mode === "cycle" ? { pedal: this.pedal, hands: 0.85 } : { walk: this.t * 11, amp: moving && !this.opts.reducedMotion ? 0.6 : 0 };
    pose(this.avatar, this.pz);
    this.stepLeaving(dt); this.stepDeparting(dt);

    // tell the server where we are, a few times a second and only when we have moved
    if (this.opts.onMove && !this.trip && this.t - this.lastReport > 0.2) {
      this.lastReport = this.t;
      if (Math.abs(p.x - this.lastSent.x) + Math.abs(p.z - this.lastSent.z) > 0.05 || Number.isNaN(this.lastSent.x)) {
        this.lastSent = { x: p.x, z: p.z };
        this.opts.onMove(Math.round(p.x * 100) / 100, Math.round(p.z * 100) / 100);
      }
    }
    for (const r of this.remotes.values()) {  // classmates glide to where the server last said they were
      const ddx = r.tx - r.obj.position.x, ddz = r.tz - r.obj.position.z;
      const k = Math.min(1, dt * 8);
      r.obj.position.x += ddx * k; r.obj.position.z += ddz * k;
      if (Math.abs(ddx) + Math.abs(ddz) > 0.08) r.obj.rotation.y = Math.atan2(ddx, ddz);
      const going = Math.abs(ddx) + Math.abs(ddz) > 0.08 && !this.opts.reducedMotion;
      r.obj.position.y = going ? Math.abs(Math.sin(this.t * 11)) * 0.1 : 0;
      pose(r.obj, { walk: this.t * 11, amp: going ? 0.65 : 0 });
    }
    for (const b of [...this.bubbles]) {  // signal bubbles: rise a little (unless motion is reduced), fade for the last half second
      const age = this.t - b.t0;
      if (age > 3.6 || !b.parent.parent) { this.dropBubble(b); continue; }
      b.s.position.y = b.y + (this.opts.reducedMotion ? 0 : Math.min(age, 0.5) * 0.8);
      (b.s.material as THREE.SpriteMaterial).opacity = age > 3.1 ? (3.6 - age) / 0.5 : 1;
    }
    (this.ring.material as THREE.MeshBasicMaterial).opacity = this.visible ? 0 : 0.5 + Math.sin(this.t * 3) * 0.3;

    const people = this.people();
    for (let i = 0; i < this.cross.length; i++) { // the signals: the timer, or red while somebody is on the zebra
      const l = signalFor(this.cross[i], this.t, people), h = this.heads[i];
      if (l !== h.shown) { h.shown = l; h.lamps.forEach((m) => showLight(m, l)); }
    }
    if (this.traffic) stepTraffic(this.traffic, dt, { x: p.x, z: p.z }, this.t, { crossings: this.cross, people, light: (c) => signalFor(c, this.t, people) });
    for (const w of this.walkers) {
      w.obj.position.x += w.dir * w.speed * dt;
      if (w.obj.position.x < -6) w.dir = 1; else if (w.obj.position.x > STREET_LEN) w.dir = -1;
      w.obj.rotation.y = w.dir > 0 ? Math.PI / 2 : -Math.PI / 2;
      w.obj.position.y = Math.abs(Math.sin(this.t * 6 + w.z)) * 0.08;
      pose(w.obj, { walk: this.t * (4 + w.speed * 2) + w.z, amp: 0.55 });
    }
    for (const tg of this.targets) {
      if (!this.reached.has(tg.id) && Math.hypot(tg.x - p.x, tg.z - p.z) < tg.r) { this.reached.add(tg.id); this.opts.onReach?.(tg.id); }
    }
    if (this.guide && this.opts.onBearing && this.t - this.lastBearing > 0.15) {
      this.lastBearing = this.t;
      const c = Math.cos(this.yawOff), sn = Math.sin(this.yawOff), fx = 11 * c - 12 * sn, fz = -11 * sn - 12 * c; // which way the view faces
      const vx = this.guide.x - p.x, vz = this.guide.z - p.z;
      this.opts.onBearing((Math.atan2(fx * vz - fz * vx, fx * vx + fz * vz) * 180) / Math.PI); // 0 is straight ahead, positive is to the right
    }
    if (this.beacon) { const a = this.beacon.getObjectByName("arrow"); if (a && !this.opts.reducedMotion) a.position.y = 5.2 + Math.sin(this.t * 3) * 0.4; }
    // who is close?
    let best: string | null = null, bd = NEAR;
    for (const fr of this.friends) {
      const d = Math.hypot(fr.obj.position.x - p.x, fr.obj.position.z - p.z);
      const near = d < NEAR;
      (fr.marker.material as THREE.MeshBasicMaterial).opacity = near ? 0.6 + Math.sin(this.t * 4) * 0.3 : 0.18;
      fr.obj.rotation.y = near ? Math.atan2(p.x - fr.obj.position.x, p.z - fr.obj.position.z) : Math.PI * 0.15;
      if (near && d < bd) { bd = d; best = fr.f.id; }
    }
    for (const pl of this.places) {
      const d = Math.hypot(pl.wx - p.x, FRIEND_Z + 1.4 - p.z);
      const near = d < NEAR + 1.2;
      (pl.marker.material as THREE.MeshBasicMaterial).opacity = near ? 0.6 + Math.sin(this.t * 4) * 0.3 : 0.28;
      if (near && d < bd) { bd = d; best = pl.p.id; }
    }
    if (best !== this.near) { this.near = best; this.opts.onNear(best); }
    // camera: behind and above the child, turned by yawOff and tilted by pitch; or, when looking around, at the child's own eyes
    if (this.firstPerson) {
      const f = rot(11, -12), n = Math.hypot(f[0], f[1]);
      this.camera.position.set(p.x, 1.55 + bob * 0.5, p.z);
      this.camera.lookAt(p.x + (f[0] / n) * 10, 1.55 + Math.tan(this.pitch) * 10, p.z + (f[1] / n) * 10);
    } else {
      const squash = 1 - 0.2 * Math.max(0, this.pitch);
      const [ox, oz] = rot(-8, 10), [tx, tz] = rot(3, -2);
      const want = new THREE.Vector3(p.x + ox * squash, Math.max(2, 6.2 + this.pitch * 7) + this.rideLift + gy, p.z + oz * squash);
      this.camera.position.lerp(want, Math.min(1, dt * 6));
      this.lookAt.lerp(new THREE.Vector3(p.x + tx, 1.3 + this.rideLift, p.z + tz), Math.min(1, dt * 8));
      this.camera.lookAt(this.lookAt);
    }
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    window.removeEventListener("keydown", this.onKey);
    window.removeEventListener("keyup", this.onKeyUp);
    const el = this.renderer.domElement;
    el.removeEventListener("pointerdown", this.onDown);
    el.removeEventListener("pointermove", this.onMovePtr);
    el.removeEventListener("pointerup", this.onUp);
    el.removeEventListener("pointercancel", this.onCancel);
    this.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      m.geometry?.dispose?.();
      const mats = Array.isArray(m.material) ? m.material : m.material ? [m.material] : [];
      mats.forEach((x) => { (x as THREE.MeshBasicMaterial).map?.dispose?.(); x.dispose(); });
    });
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}

export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl")));
  } catch {
    return false;
  }
}

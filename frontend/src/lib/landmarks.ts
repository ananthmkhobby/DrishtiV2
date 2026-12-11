import * as THREE from "three";
import { box, canvasTex, mat } from "./three-kit";

/**
 * The five street landmarks a child earns from the Daily Street Quest (one for every 7 stamps, in this order: the same order as the server's list).
 * Each is a small low-poly set piece with a name plaque, built from simple shapes and standing in its own open spot on the street.
 * `at` is where it stands; `visit` is a spot on the pavement or bridge to walk to when a child asks to be taken there.
 */
export type Landmark = {
  key: string;
  name: string;
  at: { x: number; z: number };
  visit: { x: number; z: number };
  build: () => THREE.Group;
  /** Called every frame with the time in seconds, to swing, spin or sway the parts that move. */
  animate?: (g: THREE.Group, t: number) => void;
};

const GOLD = 0xf2b632;

function plaque(text: string, w = 3.4, side: THREE.Side = THREE.DoubleSide): THREE.Mesh {
  const tex = canvasTex(512, 96, (g) => {
    g.fillStyle = "#1e1a28"; g.fillRect(0, 0, 512, 96);
    g.strokeStyle = "#f6c63a"; g.lineWidth = 6; g.strokeRect(5, 5, 502, 86);
    g.fillStyle = "#f6c63a"; g.font = "bold 44px system-ui, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(text.toUpperCase(), 256, 50, 480);
  });
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, w * 96 / 512), new THREE.MeshBasicMaterial({ map: tex, side }));
  m.name = "plaque";
  return m;
}

/** Any landmark with its parts that spin or swing keeps them by name, so `animate` can find them. */
function named<T extends THREE.Object3D>(o: T, name: string): T { o.name = name; return o; }

function bell(): THREE.Group {
  const g = new THREE.Group();
  // a gate over the lane, like the street-name gantries, with a great gold bell hanging from the beam
  for (const z of [-8.7, 9.0]) g.add(box(0.36, 7.6, 0.36, 0x6a3f2a, 0, 0, z), box(0.9, 0.3, 0.9, 0xb8a98c, 0, 0, z));
  g.add(box(0.3, 0.3, 18.2, 0x6a3f2a, 0, 7.4, 0.15));
  const pts = [[0, 0], [1.25, 0], [1.3, 0.15], [1.1, 0.7], [0.85, 1.5], [0.55, 2.0], [0.3, 2.2], [0, 2.25]].map(([r, y]) => new THREE.Vector2(r, y));
  const swing = new THREE.Group(); swing.position.set(0, 7.25, 0);
  const body = new THREE.Mesh(new THREE.LatheGeometry(pts, 24), mat(GOLD, { emissive: new THREE.Color(0x4a3000) }));
  body.position.y = -2.7; swing.add(body);
  const clapper = new THREE.Mesh(new THREE.SphereGeometry(0.28, 10, 8), mat(0x8a5a1a)); clapper.position.y = -2.95; swing.add(clapper);
  swing.add(box(0.12, 0.5, 0.12, 0x3a3a44, 0, -0.45, 0));
  g.add(named(swing, "swing"));
  const p = plaque("The Golden Bell", 4.2); p.position.set(0, 6.2, -8.7); g.add(p);
  const p2 = plaque("The Golden Bell", 4.2); p2.position.set(0, 6.2, 9.0); g.add(p2);
  return g;
}

function kite(): THREE.Group {
  const g = new THREE.Group();
  const sway = new THREE.Group(); sway.position.y = 12.5; sway.scale.setScalar(1.25);
  // the diamond, in four coloured quarters so it reads from far away
  const cols = [0xe94f8a, 0xf6c63a, 0x4fb3a1, 0x4a9bd6];
  const W = 2.2, H = 3.2;
  const quarter = (a: [number, number], b: [number, number], c: number) => {
    const s = new THREE.Shape(); s.moveTo(0, 0); s.lineTo(a[0], a[1]); s.lineTo(b[0], b[1]); s.closePath();
    return new THREE.Mesh(new THREE.ShapeGeometry(s), new THREE.MeshBasicMaterial({ color: c, side: THREE.DoubleSide }));
  };
  sway.add(quarter([0, H], [W, 0], cols[0]), quarter([W, 0], [0, -H * 0.8], cols[1]), quarter([0, -H * 0.8], [-W, 0], cols[2]), quarter([-W, 0], [0, H], cols[3]));
  const stick = new THREE.MeshBasicMaterial({ color: 0x5a3a1a });
  sway.add(new THREE.Mesh(new THREE.BoxGeometry(0.08, H * 1.8, 0.05), stick), new THREE.Mesh(new THREE.BoxGeometry(W * 2, 0.08, 0.05), stick));
  // the tail: bows on a wavy line, moved every frame
  const tail = new THREE.Group(); tail.name = "tail"; tail.position.y = -H * 0.8;
  for (let i = 0; i < 6; i++) {
    const bow = new THREE.Mesh(new THREE.PlaneGeometry(0.7, 0.4), new THREE.MeshBasicMaterial({ color: cols[i % 4], side: THREE.DoubleSide }));
    bow.position.y = -0.6 - i * 0.62; bow.rotation.z = i % 2 ? 0.7 : -0.7; tail.add(bow);
  }
  sway.add(tail);
  g.add(named(sway, "sway"));
  g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 12.5 - H * 0.8 * 1.25, 0), new THREE.Vector3(-1.2, 1.4, -3.8)]), new THREE.LineBasicMaterial({ color: 0x3a2a2a })));
  const p = plaque("The Giant Kite", 3.6); p.position.set(3.2, 2.6, 1.2); g.add(p, box(0.12, 2.4, 0.12, 0x4a3f55, 1.6, 0, 1.2), box(0.12, 2.4, 0.12, 0x4a3f55, 4.8, 0, 1.2)); // a signboard standing in the water
  return g;
}

function lanternTree(): THREE.Group {
  const g = new THREE.Group();
  g.add(box(0.7, 3.6, 0.7, 0x6a4a2a, 0, 0, 0));
  const leaf = [0x2f9a4a, 0x3fae5a, 0x278a40];
  [[0, 5, 0, 2.7], [-1.6, 4.4, 0.4, 2.0], [1.7, 4.5, -0.3, 2.0], [0.2, 6.4, 0.3, 1.8]].forEach(([x, y, z, r], i) => {
    const s = new THREE.Mesh(new THREE.IcosahedronGeometry(r, 1), mat(leaf[i % 3])); s.position.set(x, y, z); g.add(s);
  });
  // paper lanterns on every branch: one instanced mesh, in warm colours that glow
  const cols = [0xff5a4a, 0xffb23a, 0xffe05a, 0xff7ab0, 0xff8a3a];
  const N = 34;
  const lan = new THREE.InstancedMesh(new THREE.SphereGeometry(0.34, 10, 8), new THREE.MeshBasicMaterial({ fog: true }), N);
  const m4 = new THREE.Matrix4();
  for (let i = 0; i < N; i++) {
    const a = i * 2.399, r = 1.4 + (i % 5) * 0.42, y = 3.6 + ((i * 37) % 28) / 10;
    m4.compose(new THREE.Vector3(Math.cos(a) * r, y, Math.sin(a) * r), new THREE.Quaternion(), new THREE.Vector3(1, 1.25, 1));
    lan.setMatrixAt(i, m4); lan.setColorAt(i, new THREE.Color(cols[i % cols.length]));
  }
  lan.instanceMatrix.needsUpdate = true; if (lan.instanceColor) lan.instanceColor.needsUpdate = true;
  g.add(named(lan, "lanterns"));
  const halo = new THREE.Mesh(new THREE.SphereGeometry(3.6, 16, 12), new THREE.MeshBasicMaterial({ color: 0xffd44a, transparent: true, opacity: 0.12, depthWrite: false }));
  halo.position.y = 5; halo.name = "halo"; g.add(halo);
  const p = plaque("The Lantern Tree", 3.4); p.position.set(0, 1.9, 1.3); g.add(p);
  g.add(box(0.1, 1.5, 0.1, 0x4a3f55, -1.6, 0, 1.3), box(0.1, 1.5, 0.1, 0x4a3f55, 1.6, 0, 1.3));
  return g;
}

function rainbow(): THREE.Group {
  const g = new THREE.Group();
  const cols = [0xe53b3b, 0xf28c28, 0xf6d23a, 0x4cae4f, 0x3a8fd6, 0x6a4fc0];
  cols.forEach((c, i) => {
    const r = 8.6 - i * 0.55;
    const arc = new THREE.Mesh(new THREE.TorusGeometry(r, 0.3, 6, 40, Math.PI), new THREE.MeshBasicMaterial({ color: c }));
    arc.rotation.y = Math.PI / 2; g.add(arc); // an arch standing across the lane, from one pavement to the other
  });
  for (const z of [-7.2, 7.2]) for (const [dx, dy, r] of [[0, 0.6, 1.5], [0.9, 0.5, 1.15], [-0.9, 0.45, 1.1]] as const) {
    const cloud = new THREE.Mesh(new THREE.SphereGeometry(r, 10, 8), new THREE.MeshLambertMaterial({ color: 0xffffff }));
    cloud.position.set(dx, dy, z + (z < 0 ? -0.8 : 0.8)); g.add(cloud);
  }
  // one board on each face of the arch, each readable only from its own side
  const p = plaque("The Rainbow Gate", 3.6, THREE.FrontSide); p.position.set(0.12, 9.7, 0); p.rotation.y = Math.PI / 2;
  const p2 = plaque("The Rainbow Gate", 3.6, THREE.FrontSide); p2.position.set(-0.12, 9.7, 0); p2.rotation.y = -Math.PI / 2;
  g.add(p, p2);
  return g;
}

function fountain(): THREE.Group {
  const g = new THREE.Group();
  g.userData.scale = 0.9;
  g.add(box(7, 0.5, 7, 0xcfc7b6, 0, 0, 0));
  const basin = new THREE.Mesh(new THREE.CylinderGeometry(3, 3.2, 0.9, 24), mat(0xe9e2d0)); basin.position.y = 0.95; g.add(basin);
  const water = new THREE.Mesh(new THREE.CylinderGeometry(2.7, 2.7, 0.1, 24), new THREE.MeshLambertMaterial({ color: 0x5fb6e0 })); water.position.y = 1.42; g.add(water);
  g.add(box(0.5, 3.2, 0.5, 0xe9e2d0, 0, 1.4, 0));
  const dish = new THREE.Mesh(new THREE.CylinderGeometry(1.2, 0.5, 0.35, 16), mat(0xe9e2d0)); dish.position.y = 3.6; g.add(dish);
  // a star on top that turns, in gold, with a glow
  const s = new THREE.Shape(); const pts = 5;
  for (let i = 0; i < pts * 2; i++) {
    const a = (i / (pts * 2)) * Math.PI * 2 + Math.PI / 2, r = i % 2 ? 0.55 : 1.3;
    if (i) s.lineTo(Math.cos(a) * r, Math.sin(a) * r); else s.moveTo(Math.cos(a) * r, Math.sin(a) * r);
  }
  const star = new THREE.Mesh(new THREE.ExtrudeGeometry(s, { depth: 0.3, bevelEnabled: false }), new THREE.MeshBasicMaterial({ color: 0xffd23a }));
  star.position.set(0, 5.5, -0.15);
  const spin = new THREE.Group(); spin.name = "star"; spin.add(star); g.add(spin);
  const glow = new THREE.Mesh(new THREE.SphereGeometry(1.9, 14, 10), new THREE.MeshBasicMaterial({ color: 0xfff1a0, transparent: true, opacity: 0.18, depthWrite: false })); glow.position.y = 5.5; g.add(glow);
  // droplets that rise and fall around the column
  const N = 16;
  const drops = new THREE.InstancedMesh(new THREE.SphereGeometry(0.11, 6, 5), new THREE.MeshBasicMaterial({ color: 0xbfe7ff }), N);
  drops.name = "drops"; drops.frustumCulled = false; g.add(drops);
  const p = plaque("The Star Fountain", 3.6); p.position.set(0, 1.2, 3.9); p.rotation.y = 0; g.add(p);
  return g;
}

export const LANDMARKS: Landmark[] = [
  { key: "bell", name: "The Golden Bell", at: { x: 36, z: 0 }, visit: { x: 33, z: 1.5 }, build: bell,
    animate: (g, t) => { const s = g.getObjectByName("swing"); if (s) s.rotation.z = Math.sin(t * 1.3) * 0.14; } },
  { key: "kite", name: "The Giant Kite", at: { x: 151.5, z: -57 }, visit: { x: 160, z: -61 }, build: kite,
    animate: (g, t) => {
      const s = g.getObjectByName("sway"); if (s) { s.rotation.z = Math.sin(t * 0.9) * 0.16; s.position.y = 12.5 + Math.sin(t * 0.7) * 0.5; }
      g.getObjectByName("tail")?.children.forEach((c, i) => { c.position.x = Math.sin(t * 2 + i * 0.7) * 0.35 * (1 + i * 0.15); });
    } },
  { key: "lantern", name: "The Lantern Tree", at: { x: 127, z: -10.4 }, visit: { x: 127, z: -6.8 }, build: lanternTree,
    animate: (g, t) => { const h = g.getObjectByName("halo") as THREE.Mesh | undefined; if (h) (h.material as THREE.MeshBasicMaterial).opacity = 0.1 + Math.sin(t * 1.7) * 0.04; } },
  { key: "rainbow", name: "The Rainbow Gate", at: { x: -1, z: 0 }, visit: { x: 3, z: 1.5 }, build: rainbow },
  { key: "fountain", name: "The Star Fountain", at: { x: 232, z: -11 }, visit: { x: 232, z: -6.8 }, build: fountain,
    animate: (g, t) => {
      const s = g.getObjectByName("star"); if (s) s.rotation.y = t * 1.2;
      const d = g.getObjectByName("drops") as THREE.InstancedMesh | undefined;
      if (d) {
        const m = new THREE.Matrix4();
        for (let i = 0; i < d.count; i++) {
          const a = (i / d.count) * Math.PI * 2, k = (t * 0.8 + i * 0.37) % 1, r = 0.4 + 1.9 * k, y = 3.9 + 1.9 * Math.sin(Math.PI * k);
          d.setMatrixAt(i, m.makeTranslation(Math.cos(a) * r, y - 2 * k * k, Math.sin(a) * r));
        }
        d.instanceMatrix.needsUpdate = true;
      }
    } },
];

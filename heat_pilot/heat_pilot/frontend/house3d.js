// The house in 3D (three.js, in vendor/three): the floor plan you drew, with walls, doors, windows, furniture by the
// room's name, real light and soft shadows - and each room's warmth as a glow in the floor, its name and temperature
// on top. Doors and windows are guessed from the plan and can be moved by hand ("Doors and windows"); they are kept
// per floor (settings.layout_openings). No WebGL: mount() returns null and the page keeps the flat house.
import * as THREE from "./vendor/three/three.module.min.js";
import { RoundedBoxGeometry } from "./vendor/three/RoundedBoxGeometry.js";
import { EffectComposer } from "./vendor/three/EffectComposer.js";
import { RenderPass } from "./vendor/three/RenderPass.js";
import { UnrealBloomPass } from "./vendor/three/UnrealBloomPass.js";
import { OutputPass } from "./vendor/three/OutputPass.js";
import { OrbitControls } from "./vendor/three/OrbitControls.js";

const U = 0.25;                     // the wall grid, metres
const HW = 1.25, TI = 0.1, TE = 0.28; // wall height, inner and outer wall thickness
const STATE_COL = { heat: 0xff7a2f, ok: 0xffb547, low: 0x3aa0ff, off: 0x6b7280 };
const HALL = /gang|entr|hall|flur|corridor|vestibule|indgang|hallway|gang/i;
const ENTRANCE = /entr|indgang|vestibule|hall|flur|bryggers/i;

export function webglOk() {
  try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; }
}

// ---------- the plan ----------
function kindOf(r) {
  if (r.kind && r.kind !== "other") return r.kind;
  const n = (r.name || "").toLowerCase();
  if (/køkken|kitchen|küche|kök|kjøkken|keuken|cuisine/.test(n)) return "kitchen";
  if (/stue|living|wohn|vardag|stua|woonk|salon|alrum/.test(n)) return "living";
  if (/bad|bath|wc|toilet|dusch|douche/.test(n)) return "bathroom";
  if (HALL.test(n)) return "hall";
  if (/vaske|laundry|wasch|bryggers|tvätt/.test(n)) return "laundry";
  if (/kontor|office|büro|study|hobby|krea|værksted/.test(n)) return "office";
  return "bedroom";
}

function gridOf(rooms) {
  const owner = new Map();
  const add = (k, id) => { if (!owner.has(k)) owner.set(k, new Set()); owner.get(k).add(id); };
  for (const r of rooms) for (const q of r.rects) {
    const i0 = Math.round(q.x / U), i1 = Math.round((q.x + q.w) / U), j0 = Math.round(q.y / U), j1 = Math.round((q.y + q.h) / U);
    for (let i = i0; i < i1; i++) { add(`h,${i},${j0}`, r.id); add(`h,${i},${j1}`, r.id); }
    for (let j = j0; j < j1; j++) { add(`v,${i0},${j}`, r.id); add(`v,${i1},${j}`, r.id); }
  }
  const at = (px, pz) => rooms.find((r) => r.rects.some((q) => px > q.x && px < q.x + q.w && pz > q.y && pz < q.y + q.h));
  const segs = [];
  for (const k of owner.keys()) {
    const [o, a, b] = k.split(","), i = +a, j = +b, e = 0.05;
    const mx = o === "h" ? (i + 0.5) * U : i * U, mz = o === "h" ? j * U : (j + 0.5) * U;
    const A = o === "h" ? at(mx, mz - e) : at(mx - e, mz), B = o === "h" ? at(mx, mz + e) : at(mx + e, mz);
    if (A && B && A.id === B.id) continue;  // inside one room (an L-shaped room's two parts)
    segs.push({ o, i, j, ext: !A || !B, a: A?.id, b: B?.id, line: o === "h" ? j * U : i * U, at: o === "h" ? (i + 0.5) * U : (j + 0.5) * U });
  }
  return segs;
}

// Doors and windows as Energy Pilot would guess them: a door where a room meets a hall, the living room or the kitchen
// (wide between living room and kitchen), the front door in the entrance, a window about every 2.5 m outside.
export function guessOpenings(rooms) {
  const segs = gridOf(rooms), byId = Object.fromEntries(rooms.map((r) => [r.id, r]));
  const out = [];
  const runs = (list) => {  // consecutive segments on one line
    list.sort((s, t) => s.at - t.at); const rs = []; let cur = [];
    for (const s of list) { if (cur.length && s.at - cur[cur.length - 1].at > U * 1.01) { rs.push(cur); cur = []; } cur.push(s); }
    if (cur.length) rs.push(cur); return rs;
  };
  const pairs = new Map();
  for (const s of segs) if (!s.ext) { const p = `${[s.a, s.b].sort().join("|")}|${s.o}|${s.line}`; if (!pairs.has(p)) pairs.set(p, []); pairs.get(p).push(s); }
  // a door between rooms that share a wall - as in the flat house - never a wall taken away
  const doorDone = new Set();
  for (const [p, list] of pairs) {
    const [a, b] = p.split("|"), pair = [a, b].sort().join("|");
    if (doorDone.has(pair)) continue;
    const run = runs(list).sort((x, y) => y.length - x.length)[0];
    if (run.length * U < 1.3) continue;
    out.push({ k: "door", o: run[0].o, line: run[0].line, at: (run[0].at + run[run.length - 1].at) / 2, w: 0.85 }); doorDone.add(pair);
  }
  const ext = {};
  for (const s of segs) if (s.ext) (ext[`${s.o}|${s.line}`] = ext[`${s.o}|${s.line}`] || []).push(s);
  const entre = rooms.find((r) => r.k === "hall" && ENTRANCE.test(r.name)) || rooms.find((r) => r.k === "hall");
  let front = false;
  for (const list of Object.values(ext)) for (const run of runs(list)) {
    const len = run.length * U, room = run[Math.floor(run.length / 2)].a || run[Math.floor(run.length / 2)].b;
    if (!front && entre && run.some((s) => (s.a || s.b) === entre.id)) {
      const mine = run.filter((s) => (s.a || s.b) === entre.id);
      if (mine.length * U >= 1.0) { out.push({ k: "door", o: run[0].o, line: run[0].line, at: (mine[0].at + mine[mine.length - 1].at) / 2, w: 0.95, front: true }); front = true; continue; }
    }
    if (len < 1.6 || byId[room]?.k === "hall") continue;
    const n = Math.max(1, Math.round(len / 2.6));
    for (let k = 0; k < n; k++) out.push({ k: "window", o: run[0].o, line: run[0].line, at: run[0].at - U / 2 + len * (k + 0.5) / n, w: Math.min(1.3, len / n - 0.5) });
  }
  return out;
}
const openingAt = (ops, s) => ops.find((p) => p.o === s.o && Math.abs(p.line - s.line) < 0.13 && Math.abs(s.at - p.at) < p.w / 2);

// ---------- textures, drawn on a canvas ----------
function makeTextures(winter, night) {
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const tex = (w, h, draw, rep = [1, 1]) => {
    const c = document.createElement("canvas"); c.width = w; c.height = h; draw(c.getContext("2d"), w, h);
    const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...rep); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
  };
  const wood = (base) => tex(512, 512, (g, w, h) => {
    const p = 64;
    for (let y = 0; y < h; y += p) {
      let x = -rnd() * 300;
      while (x < w) {
        const len = 220 + rnd() * 200, l = 0.85 + rnd() * 0.25;
        g.fillStyle = `rgb(${base[0] * l | 0},${base[1] * l | 0},${base[2] * l | 0})`; g.fillRect(x, y, len, p);
        g.strokeStyle = "rgba(60,35,15,.18)";
        for (let i = 0; i < 6; i++) { g.beginPath(); const yy = y + rnd() * p; g.moveTo(x, yy); g.bezierCurveTo(x + len * .3, yy + rnd() * 6 - 3, x + len * .6, yy + rnd() * 6 - 3, x + len, yy); g.stroke(); }
        g.fillStyle = "rgba(40,22,8,.55)"; g.fillRect(x, y, 2, p); x += len;
      }
      g.fillStyle = "rgba(40,22,8,.5)"; g.fillRect(0, y, w, 2);
    }
  });
  return {
    oak: wood([196, 150, 100]), walnut: wood([150, 105, 70]), light: wood([215, 185, 145]),
    tile: tex(256, 256, (g, w) => { g.fillStyle = "#c9ced3"; g.fillRect(0, 0, w, w); const s = w / 4;
      for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) { const l = 225 + rnd() * 20 | 0; g.fillStyle = `rgb(${l},${l + 2},${l + 4})`; g.fillRect(i * s + 2, j * s + 2, s - 4, s - 4); } }),
    brick: tex(512, 256, (g, w, h) => { g.fillStyle = "#cbbfb2"; g.fillRect(0, 0, w, h); const bh = 32, bw = 96;
      for (let r = 0; r * bh < h; r++) for (let x = (r % 2) * -bw / 2; x < w; x += bw) { const v = rnd();
        g.fillStyle = `rgb(${150 + v * 50 | 0},${62 + v * 25 | 0},${45 + v * 15 | 0})`; g.fillRect(x + 3, r * bh + 3, bw - 6, bh - 6); } }),
    ground: tex(512, 512, (g, w) => { g.fillStyle = winter ? (night ? "#c9d3e3" : "#eef2f7") : night ? "#5f7f4a" : "#7fa35a"; g.fillRect(0, 0, w, w);
      for (let i = 0; i < 9000; i++) { const v = rnd(); g.fillStyle = winter ? `rgba(${200 + v * 55 | 0},${210 + v * 45 | 0},255,.5)` : `rgba(${60 + v * 40 | 0},${110 + v * 50 | 0},40,.5)`; g.fillRect(rnd() * w, rnd() * w, 2, 2); } }, [14, 14]),
    rug: tex(256, 256, (g, w) => { g.fillStyle = "#8a6f5a"; g.fillRect(0, 0, w, w); g.strokeStyle = "#e8dccb"; g.lineWidth = 10; g.strokeRect(16, 16, w - 32, w - 32); g.lineWidth = 3; g.strokeRect(36, 36, w - 72, w - 72); }),
    glow: tex(256, 256, (g, w) => { const gr = g.createRadialGradient(w / 2, w / 2, 0, w / 2, w / 2, w / 2); gr.addColorStop(0, "rgba(255,255,255,1)"); gr.addColorStop(1, "rgba(255,255,255,0)"); g.fillStyle = gr; g.fillRect(0, 0, w, w); }),
    rnd,
  };
}

// ---------- the scene ----------
export function mount(el, ctx) {
  if (!webglOk()) return null;
  const wrap = document.createElement("div"); wrap.className = "h3d";
  el.appendChild(wrap);
  let renderer;
  try { renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: !!ctx.shot }); } catch { wrap.remove(); return null; }
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.75));
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  wrap.appendChild(renderer.domElement);
  const lbl = document.createElement("div"); lbl.className = "h3dL"; wrap.appendChild(lbl);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 200);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.maxPolarAngle = THREE.MathUtils.degToRad(80); controls.minDistance = 6; controls.maxDistance = 60;
  let scene, composer, bloom, labels = [], state = { ctx, sig: "", editing: false, ops: null, picked: null, kind: "door" }, walls = null, center = [0, 0];
  const W = () => wrap.clientWidth || 360, H = () => Math.round(W() / (ctx.aspect || 1.2));

  function draw() {
    if (!scene) return;
    (composer || renderer).render(scene, camera);
    if (state.ctx.shot) {  // ?shot3d=1: a still picture in place of the canvas (headless screenshots can't see WebGL)
      let img = wrap.querySelector("img.h3dShot"); if (!img) { img = document.createElement("img"); img.className = "h3dShot"; img.style.cssText = "position:absolute;inset:0;width:100%"; wrap.insertBefore(img, lbl); }
      img.src = renderer.domElement.toDataURL("image/png");
    }
    for (const [d, p] of labels) { const v = p.clone().project(camera); d.style.left = ((v.x + 1) / 2 * W()) + "px"; d.style.top = ((1 - v.y) / 2 * H()) + "px"; d.style.display = v.z < 1 ? "" : "none"; }
  }
  function size() {
    const w = W(), h = H(); renderer.setSize(w, h); wrap.style.height = h + "px";
    camera.aspect = w / h; camera.updateProjectionMatrix(); composer?.setSize(w, h); draw();
  }
  controls.addEventListener("change", draw);
  const ro = new ResizeObserver(() => size()); ro.observe(wrap);

  function build(c) {
    const sky = c.sky || {}, night = sky.time === "night", dusk = sky.time === "dusk", dark = night || dusk;
    const winter = sky.season === "winter" || sky.snowing, xmas = sky.holiday === "jul";
    const rooms = c.rooms.map((r) => ({ ...r, k: kindOf(r) }));
    state.rooms = rooms;
    const all = rooms.flatMap((r) => r.rects);
    const X0 = Math.min(...all.map((q) => q.x)), X1 = Math.max(...all.map((q) => q.x + q.w)), Z0 = Math.min(...all.map((q) => q.y)), Z1 = Math.max(...all.map((q) => q.y + q.h));
    center = [(X0 + X1) / 2, (Z0 + Z1) / 2]; state.bounds = [X0, Z0, X1, Z1];
    const wx = (x) => x - center[0], wz = (z) => z - center[1];
    const T = makeTextures(winter, dark), rnd = T.rnd;
    if (scene) dispose();
    scene = new THREE.Scene();
    scene.background = new THREE.Color(night ? 0x101a33 : dusk ? 0x3a3f66 : winter ? 0xcfdcea : 0xbfd8ee);
    scene.fog = new THREE.Fog(scene.background, 40, 90);
    renderer.toneMappingExposure = night ? 0.9 : dusk ? 0.95 : 1.0;
    const M = (o) => new THREE.MeshStandardMaterial({ roughness: 0.8, ...o });
    const MAT = {
      wallIn: M({ color: 0xf1ece4, roughness: 0.95 }), top: M({ color: 0xfaf7f2 }),
      fabric: M({ color: 0x7d8790, roughness: 1 }), fabric2: M({ color: 0x5d6b5a, roughness: 1 }),
      linen: M({ color: 0xf4f1ea, roughness: 1 }), blanket: M({ color: 0x9fb4c8, roughness: 1 }), blanket2: M({ color: 0xd9a58f, roughness: 1 }),
      wood: M({ color: 0x8a5a3a, roughness: 0.6 }), woodL: M({ color: 0xc8a27a, roughness: 0.6 }),
      white: M({ color: 0xf7f7f5, roughness: 0.35 }), steel: M({ color: 0x9aa3ab, metalness: 0.8, roughness: 0.3 }),
      black: M({ color: 0x1c1d20, roughness: 0.4 }), counter: M({ color: 0x3b3e44, roughness: 0.35 }), cabinet: M({ color: 0xe8e2d8, roughness: 0.5 }),
      plant: M({ color: 0x3f7d48, roughness: 0.9 }), pot: M({ color: 0xb9744d, roughness: 0.9 }), water: M({ color: 0x9fd0e6, roughness: 0.1 }),
      win: new THREE.MeshStandardMaterial({ color: 0x332211, emissive: dark ? 0xffa94d : 0x223344, emissiveIntensity: dark ? 1.1 : 0.25 }),
      frame: M({ color: 0xf5f2ec, roughness: 0.5 }), leaf: M({ color: 0xf2eee8, roughness: 0.45 }), door: M({ color: 0x3a2a20, roughness: 0.6 }), stone: M({ color: 0x9a968f }),
      lamp: new THREE.MeshStandardMaterial({ color: 0xfff1d6, emissive: 0xffc27a, emissiveIntensity: dark ? 1.6 : 0.3 }),
      bulb: new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xffcf80, emissiveIntensity: 3 }),
    };
    state.MAT = MAT; state.T = T;
    let CUR = null; const P = () => CUR || scene;
    const box = (w, h, d, mat, x, y, z, r = 0.04, parent = P()) => {
      const g = r > 0 ? new RoundedBoxGeometry(w, h, d, 2, Math.min(r, w / 2, h / 2, d / 2)) : new THREE.BoxGeometry(w, h, d);
      const m = new THREE.Mesh(g, mat); m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; parent.add(m); return m;
    };
    state.box = box; state.wx = wx; state.wz = wz;
    // ground and plinth
    const ground = new THREE.Mesh(new THREE.PlaneGeometry(90, 90), M({ map: T.ground, roughness: 1 }));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.02; ground.receiveShadow = true; scene.add(ground);
    box(X1 - X0 + 0.6, 0.25, Z1 - Z0 + 0.6, M({ color: 0x8d8a85, roughness: 0.9 }), 0, -0.1, 0, 0.02);
    // floors
    const floorTex = (r) => r.k === "bathroom" || r.k === "laundry" ? T.tile : r.k === "kitchen" || r.k === "hall" ? T.light : r.k === "living" ? T.oak : T.walnut;
    for (const r of rooms) for (const q of r.rects) {
      const t = floorTex(r).clone(); t.needsUpdate = true; const s = r.k === "bathroom" ? 1.2 : 2.4; t.repeat.set(q.w / s, q.h / s);
      const m = new THREE.Mesh(new THREE.BoxGeometry(q.w, 0.06, q.h), M({ map: t, roughness: r.k === "bathroom" ? 0.35 : 0.55 }));
      m.position.set(wx(q.x + q.w / 2), 0.03, wz(q.y + q.h / 2)); m.receiveShadow = true; scene.add(m);
    }
    // walls, doors, windows
    state.segs = gridOf(rooms);
    state.ops = c.openings || guessOpenings(rooms);
    buildWalls();
    // furniture, mirrored the way that keeps doorways most free
    for (const r of rooms) {
      CUR = new THREE.Group(); scene.add(CUR); furnish(r, box, MAT, T, wx, wz, P); const g = CUR; CUR = null;
      fitToDoors(g, r, wx, wz);
    }
    // warmth in the floor, light in the rooms
    for (const r of rooms) {
      const col = r.temp == null || r.state === "off" ? null : new THREE.Color(STATE_COL[r.state] || STATE_COL.ok);
      for (const q of r.rects) {
        if (col) {
          const p = new THREE.Mesh(new THREE.PlaneGeometry(q.w * 1.05, q.h * 1.05), new THREE.MeshBasicMaterial({ map: T.glow, color: col, transparent: true, opacity: dark ? 0.32 : 0.3, blending: THREE.AdditiveBlending, depthWrite: false }));
          p.rotation.x = -Math.PI / 2; p.position.set(wx(q.x + q.w / 2), 0.075, wz(q.y + q.h / 2)); scene.add(p);
        }
        if (dark) { const L = new THREE.PointLight(col ? col.clone().lerp(new THREE.Color(0xffd9a8), 0.6) : 0xffd9a8, 2.2, Math.max(q.w, q.h) * 1.2, 1.8); L.position.set(wx(q.x + q.w / 2), 1.6, wz(q.y + q.h / 2)); scene.add(L); }
      }
    }
    // outside
    const tree = (x, z, s = 1, lights = false) => {
      box(0.14 * s, 0.6 * s, 0.14 * s, MAT.wood, x, 0.3 * s, z, 0);
      for (let k = 0; k < 3; k++) { const cn = new THREE.Mesh(new THREE.ConeGeometry((0.85 - k * 0.22) * s, 0.9 * s, 10), M({ color: 0x2f5d3a, roughness: 0.9 })); cn.position.set(x, (0.75 + k * 0.5) * s, z); cn.castShadow = true; scene.add(cn);
        if (winter) { const sn = new THREE.Mesh(new THREE.ConeGeometry((0.6 - k * 0.17) * s, 0.35 * s, 10), M({ color: 0xf4f7fb })); sn.position.set(x, (1.05 + k * 0.5) * s, z); scene.add(sn); } }
      if (lights) for (let k = 0; k < 18; k++) { const a = k * 2.4, hh = 0.5 + (k / 18) * 1.4; const b = new THREE.Mesh(new THREE.SphereGeometry(0.04, 6, 6), MAT.bulb); b.position.set(x + Math.cos(a) * (0.75 - hh * 0.35) * s, hh * s, z + Math.sin(a) * (0.75 - hh * 0.35) * s); scene.add(b); }
    };
    const hw = (X1 - X0) / 2, hd = (Z1 - Z0) / 2;
    tree(hw + 1.6, hd - 0.5, 1.1, xmas); tree(-hw - 2.2, -hd + 1.0, 1.4); tree(-hw - 1.3, hd + 1.6, 1.0); tree(hw + 2.8, -hd - 1.2, 1.5);
    if (xmas && dark) {
      const bulbs = new THREE.InstancedMesh(new THREE.SphereGeometry(0.025, 6, 6), MAT.bulb, 500); let n = 0;
      const along = (ax, az, bx, bz) => { const L = Math.hypot(bx - ax, bz - az), k = Math.max(1, Math.floor(L / 0.55)); for (let i = 0; i <= k && n < 500; i++) { const t = i / k; bulbs.setMatrixAt(n++, new THREE.Matrix4().makeTranslation(ax + (bx - ax) * t, HW + 0.1 - Math.abs(Math.sin(i * 0.8)) * 0.06, az + (bz - az) * t)); } };
      const o = 0.2; along(-hw - o, -hd - o, hw + o, -hd - o); along(hw + o, -hd - o, hw + o, hd + o); along(hw + o, hd + o, -hw - o, hd + o); along(-hw - o, hd + o, -hw - o, -hd - o);
      bulbs.count = n; scene.add(bulbs);
    }
    if (sky.snowing) { const g = new THREE.BufferGeometry(), pts = []; for (let i = 0; i < 900; i++) pts.push((rnd() - 0.5) * 40, rnd() * 14, (rnd() - 0.5) * 40);
      g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3)); scene.add(new THREE.Points(g, new THREE.PointsMaterial({ color: 0xffffff, size: 0.06, transparent: true, opacity: 0.8 }))); }
    // light
    scene.add(new THREE.HemisphereLight(dark ? 0x4a5d8c : 0xdfefff, dark ? 0x141a2a : winter ? 0x9aa6b4 : 0x6b7f4a, night ? 0.95 : dusk ? 1.1 : 1.4));
    const sun = new THREE.DirectionalLight(night ? 0xaac4ff : dusk ? 0xffc59a : 0xfff2dc, night ? 0.5 : dusk ? 1.2 : 2.6);
    sun.position.set(-10, dusk ? 7 : 18, -6); sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048);
    const ext = Math.max(X1 - X0, Z1 - Z0) / 2 + 4;
    Object.assign(sun.shadow.camera, { left: -ext, right: ext, top: ext, bottom: -ext, near: 1, far: 60 }); sun.shadow.bias = -0.0004; sun.shadow.radius = 4;
    scene.add(sun);
    // camera: the whole house in view
    const span = Math.max(X1 - X0, (Z1 - Z0) * 1.3);
    const az = THREE.MathUtils.degToRad(-24), el = THREE.MathUtils.degToRad(50), dist = span * 1.7 + 3;
    if (!state.camSet) { camera.position.set(Math.sin(az) * Math.cos(el) * dist, Math.sin(el) * dist, Math.cos(az) * Math.cos(el) * dist); controls.target.set(0, 0, 0.4); controls.update(); state.camSet = true; }
    // glow of lamps and windows in the dark
    composer = null;
    if (dark) {
      composer = new EffectComposer(renderer); composer.addPass(new RenderPass(scene, camera));
      bloom = new UnrealBloomPass(new THREE.Vector2(W(), H()), 0.35, 0.5, 0.92); composer.addPass(bloom); composer.addPass(new OutputPass());
    }
    setLabels(c);
    size();
  }

  function buildWalls() {
    const { MAT, T, wx, wz } = state;
    if (walls) { scene.remove(walls); walls.traverse((m) => { if (m.isMesh) m.geometry.dispose(); }); }
    walls = new THREE.Group(); scene.add(walls);
    const ops = state.ops || [];
    // runs of the same kind of piece on one line, as one box each (few meshes: fast on a phone)
    const lines = {};
    for (const s of state.segs) {
      const op = openingAt(ops, s), kind = op ? (op.k === "window" && s.ext ? "win" : op.front || (op.k === "door" && s.ext) ? "front" : op.k === "door" ? "gap" : "wall") : "wall";
      const out = s.ext ? (s.a ? 1 : -1) : 0;
      const k = `${s.o}|${s.line}|${s.ext ? "e" + out : "i"}`;
      (lines[k] = lines[k] || []).push({ ...s, kind, out });
    }
    for (const [k, list] of Object.entries(lines)) {
      list.sort((a, b) => a.at - b.at);
      let run = [];
      const flush = () => {
        if (!run.length) return;
        const s0 = run[0], kind = s0.kind, from = s0.at - U / 2, to = run[run.length - 1].at + U / 2, len = to - from, mid = (from + to) / 2;
        const ext = s0.ext, t = ext ? TE : TI, off = ext ? s0.out * (t / 2 - 0.05) : 0;
        const cx = s0.o === "h" ? mid : s0.line + off, cz = s0.o === "h" ? s0.line + off : mid;
        const sx = s0.o === "h" ? len : t, sz = s0.o === "h" ? t : len;
        let mat = MAT.wallIn;
        if (ext) { const tx = T.brick.clone(); tx.needsUpdate = true; tx.repeat.set(len / 1.2, HW / 0.6); mat = [M2(tx), M2(tx), MAT.top, MAT.top, M2(tx), M2(tx)]; }
        const piece = (y0, y1) => { const m = new THREE.Mesh(new THREE.BoxGeometry(sx + (s0.o === "h" ? 0.002 : 0), y1 - y0, sz + (s0.o === "v" ? 0.002 : 0)), mat); m.position.set(wx(cx), (y0 + y1) / 2 + 0.06, wz(cz)); m.castShadow = m.receiveShadow = true; m.userData.seg = run; walls.add(m); return m; };
        if (kind === "wall") piece(0, ext ? HW : HW - 0.1);
        else if (kind === "gap") {  // an inner door: frame, threshold and the door standing open
          const along = (u, n) => s0.o === "h" ? [wx(u), wz(s0.line + n)] : [wx(s0.line + n), wz(u)];
          for (const u of [from, to]) { const [px, pz] = along(u, 0); const post = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? 0.06 : t + 0.04, HW - 0.1, s0.o === "h" ? t + 0.04 : 0.06), MAT.frame); post.position.set(px, (HW - 0.1) / 2 + 0.06, pz); post.castShadow = true; walls.add(post); }
          const [tx, tz] = along(mid, 0), th = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len : t, 0.015, s0.o === "h" ? t : len), MAT.woodL); th.position.set(tx, 0.065, tz); walls.add(th);
          const side = s0.a ? -1 : 1, lw = len - 0.08, [lx, lz] = along(from + 0.04, side * lw / 2);
          const leaf = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? 0.04 : lw, HW - 0.15, s0.o === "h" ? lw : 0.04), MAT.leaf); leaf.position.set(lx, (HW - 0.15) / 2 + 0.07, lz); leaf.castShadow = leaf.receiveShadow = true; walls.add(leaf);
        }
        else if (kind === "win") {
          piece(0, 0.45); piece(1.15, HW);
          const g = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len : 0.04, 0.7, s0.o === "h" ? 0.04 : len), MAT.win); g.position.set(wx(cx), 0.86, wz(cz)); walls.add(g);
          const fr = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len : t + 0.04, 0.05, s0.o === "h" ? t + 0.04 : len), MAT.frame); fr.position.set(wx(cx), 0.53, wz(cz)); walls.add(fr);
        } else if (kind === "front") {
          const d = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len : 0.06, 1.15, s0.o === "h" ? 0.06 : len), MAT.door); d.position.set(wx(cx), 0.64, wz(cz)); d.castShadow = true; walls.add(d);
          const st = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len + 0.3 : 0.5, 0.12, s0.o === "h" ? 0.5 : len + 0.3), MAT.stone);
          st.position.set(wx(s0.o === "h" ? cx : cx + s0.out * 0.45), 0.02, wz(s0.o === "h" ? cz + s0.out * 0.45 : cz)); st.receiveShadow = true; walls.add(st);
        }
        if (state.editing && kind !== "wall") {  // the doors and windows stand out while you place them
          const hl = new THREE.Mesh(new THREE.BoxGeometry(s0.o === "h" ? len : t + 0.12, 0.08, s0.o === "h" ? t + 0.12 : len), new THREE.MeshBasicMaterial({ color: kind === "win" ? 0x3aa0ff : 0xff7a2f }));
          hl.position.set(wx(cx), HW + 0.2, wz(cz)); walls.add(hl);
        }
        run = [];
      };
      for (const s of list) { if (run.length && (s.kind !== run[0].kind || s.at - run[run.length - 1].at > U * 1.01)) flush(); run.push(s); }
      flush();
    }
  }
  const M2 = (map) => new THREE.MeshStandardMaterial({ map, roughness: 0.85 });

  // Furniture keeps clear of doorways: tried as it is and mirrored both ways; the way with least in front of a door wins.
  function fitToDoors(g, r, wx, wz) {
    const zones = [];
    for (const p of state.ops || []) {
      if (p.k !== "door") continue;
      const along0 = p.at - p.w / 2 - 0.1, along1 = p.at + p.w / 2 + 0.1, dd = 0.9;
      for (const side of [-1, 1]) {
        const probe = p.o === "h" ? [p.at, p.line + side * 0.2] : [p.line + side * 0.2, p.at];
        if (!r.rects.some((q) => probe[0] > q.x && probe[0] < q.x + q.w && probe[1] > q.y && probe[1] < q.y + q.h)) continue;
        const a = p.line, b = p.line + side * dd;
        zones.push(p.o === "h" ? [along0, Math.min(a, b), along1, Math.max(a, b)] : [Math.min(a, b), along0, Math.max(a, b), along1]);
      }
    }
    if (!zones.length) return;
    const bb = new THREE.Box3(), q = r.rects[0], cx = wx(q.x + q.w / 2), cz = wz(q.y + q.h / 2);
    const count = () => { let n = 0; g.updateMatrixWorld(true); g.traverse((m) => { if (!m.isMesh) return; bb.setFromObject(m); if (bb.max.y < 0.12) return;
      for (const [a, b, c2, d] of zones) if (bb.max.x > wx(a) && bb.min.x < wx(c2) && bb.max.z > wz(b) && bb.min.z < wz(d)) { n++; return; } }); return n; };
    let best = null;
    for (const [mx, mz] of [[1, 1], [-1, 1], [1, -1], [-1, -1]]) {
      g.scale.set(mx, 1, mz); g.position.set(mx < 0 ? 2 * cx : 0, 0, mz < 0 ? 2 * cz : 0);
      const n = count(); if (!best || n < best[0]) best = [n, mx, mz];
    }
    g.scale.set(best[1], 1, best[2]); g.position.set(best[1] < 0 ? 2 * cx : 0, 0, best[2] < 0 ? 2 * cz : 0);
  }

  function setLabels(c) {
    lbl.innerHTML = ""; labels = [];
    const { wx, wz } = state;
    for (const r of c.rooms) {
      if (!r.rects.length) continue;
      const q = r.rects.reduce((a, b) => (b.w * b.h > a.w * a.h ? b : a));
      const d = document.createElement("button"); d.type = "button"; d.className = "h3dR" + (r.temp == null ? " nt" : "");
      d.innerHTML = `<b></b>${r.temp != null ? `<i class="${r.state || "ok"}"></i>` : ""}`;
      d.querySelector("b").textContent = r.name; if (r.temp != null) d.querySelector("i").textContent = c.fmt(r.temp);
      if (r.id && c.onRoom && !r.extra) d.onclick = () => !state.editing && c.onRoom(r.id);
      lbl.appendChild(d); labels.push([d, new THREE.Vector3(wx(q.x + q.w / 2), 0.4, wz(q.y + q.h / 2))]);
    }
  }

  function dispose() {
    scene.traverse((o) => { if (o.isMesh || o.isPoints || o.isInstancedMesh) { o.geometry.dispose(); (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => { m.map?.dispose(); m.dispose(); }); } });
    composer?.dispose?.();
  }

  // ---------- placing doors and windows by hand ----------
  const ray = new THREE.Raycaster(), ptr = new THREE.Vector2(), plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -0.6), hit = new THREE.Vector3();
  function planAt(ev) {
    const rc = renderer.domElement.getBoundingClientRect();
    ptr.set(((ev.clientX - rc.left) / rc.width) * 2 - 1, -((ev.clientY - rc.top) / rc.height) * 2 + 1);
    ray.setFromCamera(ptr, camera); if (!ray.ray.intersectPlane(plane, hit)) return null;
    return [hit.x + center[0], hit.z + center[1]];
  }
  function nearestWall(p) {
    let best = null;
    for (const s of state.segs) {
      const d = s.o === "h" ? Math.abs(p[1] - s.line) + Math.max(0, Math.abs(p[0] - s.at) - U / 2) : Math.abs(p[0] - s.line) + Math.max(0, Math.abs(p[1] - s.at) - U / 2);
      if (d < 0.5 && (!best || d < best[0])) best = [d, s];
    }
    return best && best[1];
  }
  function runOf(s) {  // how far an opening may slide: the wall it sits in, between the rooms it joins
    const same = state.segs.filter((t) => t.o === s.o && Math.abs(t.line - s.line) < 0.01 && t.ext === s.ext && t.a === s.a && t.b === s.b).map((t) => t.at).sort((a, b) => a - b);
    let lo = s.at, hi = s.at;
    while (same.includes(+(lo - U).toFixed(3)) || same.some((x) => Math.abs(x - (lo - U)) < 0.001)) lo -= U;
    while (same.some((x) => Math.abs(x - (hi + U)) < 0.001)) hi += U;
    return [lo - U / 2, hi + U / 2];
  }
  let down = null;
  renderer.domElement.addEventListener("pointerdown", (ev) => {
    if (!state.editing) return;
    const p = planAt(ev); if (!p) return;
    const s = nearestWall(p); if (!s) return;
    const op = openingAt(state.ops, s);
    down = { x: ev.clientX, y: ev.clientY, s, op, moved: false, start: op ? op.at : 0, p0: s.o === "h" ? p[0] : p[1] };
    renderer.domElement.setPointerCapture(ev.pointerId);
  });
  renderer.domElement.addEventListener("pointermove", (ev) => {
    if (!down || !down.op) return;
    if (Math.hypot(ev.clientX - down.x, ev.clientY - down.y) > 6) down.moved = true;
    if (!down.moved) return;
    const p = planAt(ev); if (!p) return;
    const [lo, hi] = runOf(down.s), op = down.op, along = down.start + ((down.s.o === "h" ? p[0] : p[1]) - down.p0);
    op.at = Math.round(Math.min(hi - op.w / 2, Math.max(lo + op.w / 2, along)) / 0.05) * 0.05;
    buildWalls(); draw();
  });
  renderer.domElement.addEventListener("pointerup", () => {
    if (!down) return;
    const d = down; down = null;
    if (d.moved) return;
    if (d.op) state.ops = state.ops.filter((x) => x !== d.op);  // tap on a door or window: gone
    else {
      const [lo, hi] = runOf(d.s), w = state.kind === "window" ? 1.2 : 0.9;
      if (hi - lo < w) return;
      const at = Math.min(hi - w / 2, Math.max(lo + w / 2, Math.round(d.p0 / 0.05) * 0.05));
      state.ops.push({ k: state.kind, o: d.s.o, line: d.s.line, at, w, ...(state.kind === "door" && d.s.ext ? { front: true } : {}) });
    }
    buildWalls(); draw();
  });

  const api = {
    el: wrap,
    update(c) {
      ctx = c; state.ctx = c;
      const sig = JSON.stringify([c.rooms.map((r) => [r.id, r.rects, r.kind, r.name]), c.openings, c.sky?.time, c.sky?.holiday, c.sky?.season, c.sky?.snowing]);
      if (state.editing) return;  // not under your fingers while you place doors and windows
      state.sig = sig; build(c);
    },
    edit(on, kind) {
      state.editing = on; if (kind) state.kind = kind;
      controls.enableRotate = !on;
      if (on) { state.before = JSON.parse(JSON.stringify(state.ops)); state.camBefore = camera.position.clone();
        const [X0, Z0, X1, Z1] = state.bounds, span = Math.max(X1 - X0, (Z1 - Z0) * 1.25);
        camera.position.set(0, span * 1.5 + 2, 0.01); controls.target.set(0, 0, 0); controls.update(); }
      else if (state.camBefore) { camera.position.copy(state.camBefore); controls.target.set(0, 0, 0.4); controls.update(); }
      buildWalls(); draw();
    },
    kind(k) { state.kind = k; },
    openings() { return state.ops; },
    cancel() { state.ops = state.before || state.ops; api.edit(false); },
    reset() { state.ops = guessOpenings(state.rooms); buildWalls(); draw(); },
    attach(parent) { if (wrap.parentNode !== parent) parent.appendChild(wrap); size(); },
    destroy() { ro.disconnect(); dispose(); renderer.dispose(); wrap.remove(); },
  };
  state.sig = "";
  api.update(ctx);
  return api;
}

// ---------- furniture, by the room's kind and name ----------
function furnish(r, box, MAT, T, wx, wz, P) {
  const q = r.rects.reduce((a, b) => (b.w * b.h > a.w * a.h ? b : a)), x0 = wx(q.x), z0 = wz(q.y), w = q.w, d = q.h, cx = x0 + w / 2, cz = z0 + d / 2;
  const name = (r.name || "").toLowerCase(), small = Math.min(w, d) < 2.2;
  const rugAt = (rw, rd, x, z) => { const m = new THREE.Mesh(new THREE.BoxGeometry(rw, 0.02, rd), new THREE.MeshStandardMaterial({ map: T.rug, roughness: 1 })); m.position.set(x, 0.07, z); m.receiveShadow = true; P().add(m); };
  const bed = (bx, bz, bw, bl, cover = MAT.blanket) => {
    const g = new THREE.Group(); g.position.set(bx, 0, bz); P().add(g);
    box(bw + 0.1, 0.9, 0.08, MAT.wood, 0, 0.5, -bl / 2, 0.03, g); box(bw, 0.28, bl, MAT.wood, 0, 0.2, 0, 0.03, g);
    box(bw - 0.06, 0.2, bl - 0.08, MAT.linen, 0, 0.42, 0.02, 0.08, g); box(bw - 0.02, 0.08, bl * 0.62, cover, 0, 0.54, bl * 0.18, 0.04, g);
    const two = bw > 1.2, pw = two ? bw / 2 - 0.12 : bw - 0.2;
    for (let k = 0; k < (two ? 2 : 1); k++) box(pw, 0.14, 0.38, MAT.linen, two ? (k ? 1 : -1) * (pw / 2 + 0.05) : 0, 0.6, -bl / 2 + 0.3, 0.07, g);
    box(0.42, 0.45, 0.4, MAT.woodL, bw / 2 + 0.35, 0.29, -bl / 2 + 0.25, 0.03, g); box(0.16, 0.22, 0.16, MAT.lamp, bw / 2 + 0.35, 0.63, -bl / 2 + 0.25, 0.05, g);
  };
  const plant = (x, z) => { box(0.35, 0.4, 0.35, MAT.pot, x, 0.26, z, 0.08); const p = new THREE.Mesh(new THREE.IcosahedronGeometry(0.4, 1), MAT.plant); p.position.set(x, 0.82, z); p.castShadow = true; P().add(p); };
  if (r.k === "bathroom") {
    if (w > 1.9 && d > 1.9) { box(0.75, 0.55, 1.6, MAT.white, x0 + 0.45, 0.33, z0 + 0.9, 0.12); box(0.6, 0.12, 1.45, MAT.water, x0 + 0.45, 0.56, z0 + 0.9, 0.05); }
    else box(0.9, 0.06, 0.9, MAT.white, x0 + 0.5, 0.09, z0 + 0.5, 0.02);
    box(0.9, 0.85, 0.5, MAT.cabinet, x0 + w - 0.7, 0.48, z0 + 0.32, 0.03); box(0.55, 0.08, 0.4, MAT.white, x0 + w - 0.7, 0.93, z0 + 0.32, 0.04);
    box(0.4, 0.45, 0.55, MAT.white, x0 + w - 0.35, 0.28, z0 + d - 0.45, 0.12);
  } else if (r.k === "laundry") {
    box(0.6, 0.85, 0.6, MAT.white, x0 + 0.4, 0.48, z0 + 0.4, 0.05); box(0.6, 0.85, 0.6, MAT.white, x0 + 1.05, 0.48, z0 + 0.4, 0.05);
    box(0.35, 0.05, 0.35, MAT.black, x0 + 0.4, 0.91, z0 + 0.7, 0.02);
  } else if (r.k === "living") {
    const sz = cz - d * 0.08;
    rugAt(Math.min(2.2, w - 1.0), Math.min(2.8, d - 1.2), cx, sz);
    const so = new THREE.Group(); so.position.set(x0 + w - 0.55, 0, sz); P().add(so); const L = Math.min(2.4, d - 1.4);
    box(0.9, 0.42, L, MAT.fabric, 0, 0.27, 0, 0.1, so); box(0.25, 0.75, L, MAT.fabric, 0.33, 0.45, 0, 0.1, so);
    box(0.85, 0.55, 0.22, MAT.fabric, 0, 0.35, -L / 2, 0.1, so); box(0.85, 0.55, 0.22, MAT.fabric, 0, 0.35, L / 2, 0.1, so);
    for (const z of [-L / 4, L / 4]) box(0.62, 0.14, L / 2 - 0.15, MAT.fabric2, -0.05, 0.53, z, 0.07, so);
    if (w > 2.6) { box(0.7, 0.35, 1.2, MAT.woodL, cx - 0.1, 0.25, sz, 0.05); box(0.4, 0.55, 1.8, MAT.wood, x0 + 0.25, 0.33, sz, 0.03); box(0.06, 0.7, 1.4, MAT.black, x0 + 0.25, 1.0, sz, 0.02); }
    plant(x0 + w - 0.4, z0 + d - 0.5);
    box(0.05, 1.4, 0.05, MAT.black, x0 + w - 0.35, 0.76, z0 + 0.6, 0); box(0.36, 0.3, 0.36, MAT.lamp, x0 + w - 0.35, 1.5, z0 + 0.6, 0.12);
    for (const p of r.rects) if (p !== q && p.w > 2 && p.h > 2) {  // a second part: dining
      const px = wx(p.x + p.w / 2), pz = wz(p.y + p.h / 2), long = p.w > p.h, tl = Math.min(2.0, (long ? p.w : p.h) - 1.4);
      box(long ? tl : 1.0, 0.06, long ? 1.0 : tl, MAT.woodL, px, 0.78, pz, 0.03);
      for (const s of [-1, 1]) for (const t of [-1, 1]) box(0.06, 0.72, 0.06, MAT.woodL, px + (long ? s * (tl / 2 - 0.1) : s * 0.4), 0.4, pz + (long ? t * 0.4 : t * (tl / 2 - 0.1)), 0);
      for (let k = 0; k < 3; k++) for (const s of [-1, 1]) { const a = (k - 1) * tl / 3;
        box(0.45, 0.05, 0.45, MAT.wood, px + (long ? a : s * 0.75), 0.48, pz + (long ? s * 0.75 : a), 0.02); }
      box(0.3, 0.2, 0.3, MAT.lamp, px, 1.35, pz, 0.1);
    }
  } else if (r.k === "kitchen") {
    box(w - 0.2, 0.86, 0.62, MAT.cabinet, cx, 0.49, z0 + 0.36, 0.02); box(w - 0.18, 0.05, 0.66, MAT.counter, cx, 0.94, z0 + 0.36, 0.01);
    box(0.55, 0.02, 0.45, MAT.black, cx + 0.4, 0.975, z0 + 0.36, 0.01); box(0.5, 0.04, 0.38, MAT.steel, cx - 0.6, 0.975, z0 + 0.36, 0.02);
    box(0.65, 1.9, 0.65, MAT.steel, x0 + w - 0.45, 1.01, z0 + 0.4, 0.04);
    if (d > 3.2 && w > 2.4) { box(0.95, 0.9, 1.4, MAT.cabinet, cx, 0.51, cz + 0.5, 0.03); box(1.05, 0.05, 1.5, MAT.counter, cx, 0.98, cz + 0.5, 0.02);
      for (const z of [-0.45, 0.15]) box(0.35, 0.65, 0.35, MAT.wood, cx - 0.7, 0.4, cz + 0.5 + z, 0.05);
      box(0.3, 0.25, 0.3, MAT.lamp, cx, 1.35, cz + 0.5, 0.12); }
  } else if (r.k === "hall") {
    rugAt(Math.max(0.6, (w > d ? w : 0.6) * 0.7), Math.max(0.55, (w > d ? 0.55 : d * 0.7)), cx, cz);
    if (ENTRANCE.test(name)) { box(0.4, 0.45, Math.min(1.2, d - 0.6), MAT.woodL, x0 + 0.3, 0.29, cz, 0.04); box(0.05, 1.7, 0.05, MAT.black, x0 + w - 0.3, 0.9, z0 + 0.4, 0); }
  } else if (r.k === "office") {
    box(1.4, 0.05, 0.7, MAT.woodL, cx, 0.75, z0 + 0.45, 0.02); box(1.3, 0.7, 0.04, MAT.woodL, cx, 0.38, z0 + 0.15, 0.01);
    box(0.5, 0.45, 0.5, MAT.fabric2, cx, 0.3, z0 + 1.1, 0.06); box(0.6, 0.35, 0.03, MAT.black, cx, 1.0, z0 + 0.25, 0.01);
    box(0.4, 1.8, Math.min(1.6, d - 1), MAT.wood, x0 + w - 0.25, 0.96, cz + 0.3, 0.02);
  } else {
    // a bedroom: two beds when the name holds two people ("&", "og", "and"), a double bed for the main bedroom
    const two = /&| og | and | und | och /.test(name), main = /sove|master|bedroom|schlaf|sovrum|soverom|slaapkamer|chambre/.test(name) && !two;
    if (two && w > 2.6) { bed(x0 + 0.65, z0 + 1.15, 0.95, 2.0, MAT.blanket2); bed(x0 + w - 1.0, z0 + 1.15, 0.95, 2.0); }
    else if (main && w > 2.6) bed(cx - 0.2, z0 + 1.25, 1.65, 2.05);
    else bed(x0 + 0.75, z0 + 1.2, small ? 0.9 : 1.0, 2.0, MAT.blanket2);
    if (!two && !main && w > 2.8) { box(1.2, 0.05, 0.6, MAT.woodL, x0 + w - 0.75, 0.75, z0 + d - 0.45, 0.02); box(1.1, 0.7, 0.04, MAT.woodL, x0 + w - 0.75, 0.38, z0 + d - 0.2, 0.01); box(0.45, 0.45, 0.45, MAT.fabric2, x0 + w - 0.75, 0.3, z0 + d - 0.95, 0.06); }
    if (d > 3) box(1.0, 1.9, 0.55, MAT.cabinet, x0 + w - 0.65, 1.0, z0 + d - 0.35 - (two || main ? 0 : 1.4), 0.03);
  }
}

"use client";

import React, { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { ConveyorBelt, FactorySnapshot, Machine } from "./factory-types";

// Grid coordinates shared with the 2.5D scene (0..12 x 0..5), mapped to world units.
const S = 1.55;
const NODE: Record<string, [number, number]> = {
  "RAW-STOCK": [0.2, 2.3], "J1-INBOUND": [1.5, 2.3], "M1-SMT-A": [3.0, 0.9], "J2-XOVER-1": [4.3, 2.3],
  "M2-REFLOW-A": [5.5, 0.9], "J3-XOVER-2": [6.8, 2.3], "M3-AOI-A": [8.0, 0.9], "M4-SMT-B": [3.0, 3.7],
  "M5-PRESS-B": [5.5, 3.7], "M6-TEST-B": [8.0, 3.7], "J4-QC-MERGE": [9.2, 2.3], "QC-1": [10.4, 2.3], "FINISHED-GOODS": [11.6, 2.3],
};
const W = ([gx, gy]: [number, number]): [number, number] => [(gx - 6) * S, (gy - 2.4) * S];
export function worldOf(id: string): THREE.Vector3 | null {
  const p = NODE[id];
  if (!p) return null;
  const [x, z] = W(p);
  return new THREE.Vector3(x, 0, z);
}

function beltGrid(b: ConveyorBelt): [number, number][] {
  switch (b.id) {
    case "C-X12": return [NODE["J2-XOVER-1"], NODE[b.to_node === "M2-REFLOW-A" ? "M2-REFLOW-A" : "M5-PRESS-B"]];
    case "C-X23": return [NODE["J3-XOVER-2"], NODE[b.to_node === "M6-TEST-B" ? "M6-TEST-B" : "M3-AOI-A"]];
    case "C-A2": return [NODE["M1-SMT-A"], [4.1, 0.9], NODE["M2-REFLOW-A"]];
    case "C-B2": return [NODE["M4-SMT-B"], [4.1, 3.7], NODE["M5-PRESS-B"]];
    case "C-A3": return [NODE["M2-REFLOW-A"], [6.6, 0.9], NODE["M3-AOI-A"]];
    case "C-B3": return [NODE["M5-PRESS-B"], [6.6, 3.7], NODE["M6-TEST-B"]];
    default: return [NODE[b.from_node] ?? [0.5, 2.3], NODE[b.to_node] ?? [10, 2.3]];
  }
}
const toWorld = (pts: [number, number][]) => pts.map((p) => { const [x, z] = W(p); return new THREE.Vector3(x, 0.3, z); });

function along(pts: THREE.Vector3[], t: number, out: THREE.Vector3) {
  const k = Math.max(0, Math.min(1, t));
  const lens = pts.slice(1).map((p, i) => p.distanceTo(pts[i]));
  let d = k * lens.reduce((a, b) => a + b, 0);
  for (let i = 0; i < lens.length; i++) {
    if (d <= lens[i] || i === lens.length - 1) return out.lerpVectors(pts[i], pts[i + 1], lens[i] ? Math.min(1, d / lens[i]) : 0);
    d -= lens[i];
  }
  return out.copy(pts[0]);
}

const SKU = { "PCB-CTRL": 0x3b82f6, "SENSOR-MOD": 0x14b8a6, "PWR-BOARD": 0x8b5cf6 } as const;
const STATUS_LIGHT: Record<string, number> = { RUNNING: 0x34d399, IDLE: 0x64748b, FAILED: 0xff3b30, OVERLOADED: 0xf59e0b, MAINTENANCE: 0x60a5fa };

function stripeTexture() {
  const c = document.createElement("canvas");
  c.width = 64; c.height = 16;
  const g = c.getContext("2d")!;
  g.fillStyle = "#2c3944"; g.fillRect(0, 0, 64, 16);
  g.fillStyle = "#6a7d8c";
  for (let x = 0; x < 64; x += 16) g.fillRect(x, 0, 6, 16);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

type Props = {
  snapshot: FactorySnapshot;
  selectedId: string | null;
  onSelect: (id: string) => void;
  highlight?: string[];
  /** Nodes the camera should frame (presentation); null = whole plant. */
  focusIds?: string[] | null;
  focusDistance?: number;
  paused?: boolean;
  /** Pixels at the right edge covered by overlay UI; the scene is shifted to stay centred in the free area. */
  insetRight?: number;
  className?: string;
};

export default function Factory3D({ snapshot, selectedId, onSelect, highlight = [], focusIds = null, focusDistance = 10, paused = false, insetRight = 0, className = "" }: Props) {
  const host = useRef<HTMLDivElement | null>(null);
  const labelHost = useRef<HTMLDivElement | null>(null);
  const live = useRef({ snapshot, selectedId, highlight, paused, onSelect, focusIds, focusDistance, insetRight });
  live.current = { snapshot, selectedId, highlight, paused, onSelect, focusIds, focusDistance, insetRight };
  const focusKey = `${focusIds?.join("|") ?? "all"}@${focusDistance}`;
  const api = useRef<{ refocus: () => void } | null>(null);
  useEffect(() => { api.current?.refocus(); }, [focusKey]);

  useEffect(() => {
    const el = host.current!;
    const labels = labelHost.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.35;
    el.appendChild(renderer.domElement);
    renderer.domElement.style.display = "block";

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x0b1014);
    scene.fog = new THREE.Fog(0x0b1014, 28, 52);
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    const HOME = { target: new THREE.Vector3(0.9, 0, 0), dir: new THREE.Vector3(0.62, 0.74, 0.86).normalize(), dist: 24 };
    camera.position.copy(HOME.target).addScaledVector(HOME.dir, HOME.dist);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI * 0.46;
    controls.minDistance = 5;
    controls.maxDistance = 34;
    controls.target.copy(HOME.target);
    controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };

    scene.add(new THREE.HemisphereLight(0xc4d8ec, 0x2a343c, 1.5));
    const sun = new THREE.DirectionalLight(0xfff1dd, 1.5);
    sun.position.set(7, 14, 8);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -16, right: 16, top: 10, bottom: -10, near: 1, far: 40 });
    sun.shadow.bias = -0.0004;
    scene.add(sun);
    const fill = new THREE.PointLight(0x5ab0ff, 22, 30);
    fill.position.set(-8, 6, -6);
    scene.add(fill);

    // floor, grid and the two production lanes
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(40, 22), new THREE.MeshStandardMaterial({ color: 0x233039, roughness: 0.85, metalness: 0.1 }));
    floor.rotation.x = -Math.PI / 2;
    floor.receiveShadow = true;
    scene.add(floor);
    const grid = new THREE.GridHelper(40, 40, 0x35495a, 0x2a3a47);
    grid.position.y = 0.01;
    scene.add(grid);
    const lane = (z: number, color: number) => {
      const m = new THREE.Mesh(new THREE.PlaneGeometry(19, 2.7), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.07 }));
      m.rotation.x = -Math.PI / 2; m.position.set(0.5, 0.015, z); scene.add(m);
    };
    lane(W([0, 0.9])[1], 0xf2a93b);
    lane(W([0, 3.7])[1], 0x52bfdc);

    const mat = (c: number, o: Record<string, number> = {}) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.5, metalness: 0.55, ...o });
    const box = (w: number, h: number, d: number, m: THREE.Material, x = 0, y = 0, z = 0, parent?: THREE.Object3D) => {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
      mesh.position.set(x, y, z); mesh.castShadow = true; mesh.receiveShadow = true;
      parent?.add(mesh);
      return mesh;
    };

    // ---- machines
    type MachineRig = { group: THREE.Group; body: THREE.Mesh; light: THREE.Mesh; lightMat: THREE.MeshStandardMaterial; bodyMat: THREE.MeshStandardMaterial; mover: THREE.Object3D | null; kind: string; smoke: THREE.Mesh[]; ring: THREE.Mesh; label: HTMLDivElement; queue: THREE.Mesh[]; pick: THREE.Object3D[] };
    const rigs = new Map<string, MachineRig>();
    const machineIds = Object.keys(NODE).filter((k) => k.startsWith("M"));
    const smokeGeo = new THREE.SphereGeometry(0.32, 10, 8);
    for (const id of machineIds) {
      const [x, z] = W(NODE[id]);
      const g = new THREE.Group();
      g.position.set(x, 0, z);
      const bodyMat = mat(0x6d8294, { roughness: 0.45, metalness: 0.5 });
      box(2.5, 0.22, 1.7, mat(0x2c3944, { metalness: 0.3 }), 0, 0.11, 0, g);
      const body = box(2.1, 1.15, 1.35, bodyMat, 0, 0.8, 0, g);
      box(2.14, 0.08, 1.39, mat(0xf2a93b, { metalness: 0.2, roughness: 0.6 }), 0, 1.4, 0, g); // accent band
      box(1.1, 0.5, 0.04, mat(0x0d1318, { metalness: 0.2 }), -0.3, 0.85, 0.69, g); // control panel
      let mover: THREE.Object3D | null = null;
      const kind = id.includes("SMT") ? "smt" : id.includes("REFLOW") ? "oven" : id.includes("AOI") ? "aoi" : id.includes("PRESS") ? "press" : "test";
      if (kind === "smt") { // gantry with a moving pick-and-place head
        box(2.2, 0.08, 0.1, mat(0x9aa7b2), 0, 1.75, 0, g);
        mover = box(0.28, 0.4, 0.28, mat(0xf2a93b), 0, 1.6, 0, g);
        box(0.06, 0.4, 0.06, mat(0x9aa7b2), -1.05, 1.58, 0, g); box(0.06, 0.4, 0.06, mat(0x9aa7b2), 1.05, 1.58, 0, g);
      } else if (kind === "oven") {
        for (const dx of [-0.55, 0.55]) { const ch = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.22, 0.7, 16), mat(0x58626b)); ch.position.set(dx, 1.85, -0.2); ch.castShadow = true; g.add(ch); }
        box(1.6, 0.06, 0.5, new THREE.MeshStandardMaterial({ color: 0x331a10, emissive: 0xff6a1a, emissiveIntensity: 0.9 }), 0, 0.9, 0.7, g); // heater window
      } else if (kind === "aoi") {
        box(0.1, 0.9, 0.1, mat(0x9aa7b2), -0.9, 1.9, 0, g); box(0.1, 0.9, 0.1, mat(0x9aa7b2), 0.9, 1.9, 0, g); box(1.9, 0.1, 0.1, mat(0x9aa7b2), 0, 2.35, 0, g);
        mover = box(0.3, 0.22, 0.3, mat(0x52bfdc, { emissive: 0x52bfdc, emissiveIntensity: 0.6 }), 0, 2.2, 0, g);
      } else if (kind === "press") {
        box(0.1, 1.1, 0.1, mat(0x9aa7b2), -0.8, 2.0, -0.5, g); box(0.1, 1.1, 0.1, mat(0x9aa7b2), 0.8, 2.0, -0.5, g);
        mover = box(1.5, 0.28, 0.9, mat(0x7c8996), 0, 1.9, -0.1, g);
      } else {
        for (let i = 0; i < 4; i++) box(0.36, 0.12, 0.05, mat(0x1d262d), -0.75 + i * 0.5, 1.7, 0.1, g);
        mover = box(0.08, 0.5, 0.08, mat(0x9aa7b2), 0.9, 1.8, -0.5, g);
      }
      const lightMat = new THREE.MeshStandardMaterial({ color: 0x34d399, emissive: 0x34d399, emissiveIntensity: 1.6 });
      const light = new THREE.Mesh(new THREE.SphereGeometry(0.1, 12, 10), lightMat);
      light.position.set(0.8, 1.55, 0.66); g.add(light);
      const smoke: THREE.Mesh[] = [];
      for (let i = 0; i < 7; i++) {
        const s = new THREE.Mesh(smokeGeo, new THREE.MeshBasicMaterial({ color: 0x33383d, transparent: true, opacity: 0.5, depthWrite: false }));
        s.visible = false; g.add(s); smoke.push(s);
      }
      const ring = new THREE.Mesh(new THREE.RingGeometry(1.5, 1.62, 48), new THREE.MeshBasicMaterial({ color: 0xf2a93b, transparent: true, opacity: 0.9, side: THREE.DoubleSide }));
      ring.rotation.x = -Math.PI / 2; ring.position.y = 0.04; ring.visible = false; g.add(ring);
      const queue: THREE.Mesh[] = [];
      for (let i = 0; i < 6; i++) { const q = box(0.3, 0.2, 0.3, mat(0xf2a93b, { metalness: 0.2 }), -1.5 - (i % 3) * 0.34, 0.42 + Math.floor(i / 3) * 0.22, -0.4 + (i % 3) * 0.36, g); q.visible = false; q.position.x = -1.5; queue.push(q); }
      body.userData.mid = id;
      scene.add(g);
      const label = document.createElement("div");
      label.className = "f3d-label";
      labels.appendChild(label);
      rigs.set(id, { group: g, body, light, lightMat, bodyMat, mover, kind, smoke, ring, label, queue, pick: [body] });
    }

    // ---- junctions, stations, belts
    const junctions = new Map<string, { mesh: THREE.Mesh; m: THREE.MeshStandardMaterial }>();
    for (const id of Object.keys(NODE).filter((k) => k.startsWith("J"))) {
      const [x, z] = W(NODE[id]);
      const m = new THREE.MeshStandardMaterial({ color: 0x2b3944, emissive: 0x000000, metalness: 0.6, roughness: 0.4 });
      const mesh = new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.4, 0.34, 24), m);
      mesh.position.set(x, 0.2, z); mesh.castShadow = true; scene.add(mesh); junctions.set(id, { mesh, m });
    }
    const station = (id: string, w: number, h: number, d: number, color: number) => {
      const [x, z] = W(NODE[id]);
      const g = new THREE.Group(); g.position.set(x, 0, z);
      box(w, h, d, mat(color, { metalness: 0.3 }), 0, h / 2 + 0.1, 0, g);
      scene.add(g); return g;
    };
    const rawG = station("RAW-STOCK", 1.1, 0.7, 1.1, 0x4a5560);
    for (let i = 0; i < 3; i++) box(0.5, 0.4, 0.5, mat(0x7a5a38, { metalness: 0.1, roughness: 0.8 }), -0.3 + i * 0.3, 0.95 + i * 0.1, i % 2 ? 0.2 : -0.2, rawG);
    const qcG = station("QC-1", 1.5, 1.0, 1.4, 0x1f3a5a);
    const qcBeamMat = new THREE.MeshBasicMaterial({ color: 0x52bfdc, transparent: true, opacity: 0.55 });
    const qcBeam = new THREE.Mesh(new THREE.PlaneGeometry(1.3, 0.05), qcBeamMat); qcBeam.rotation.x = -Math.PI / 2; qcBeam.position.y = 1.15; qcG.add(qcBeam);
    box(1.6, 0.1, 1.5, mat(0x52bfdc, { emissive: 0x1d5a70, emissiveIntensity: 0.6 }), 0, 1.15, 0, qcG);
    const fgG = station("FINISHED-GOODS", 1.5, 0.5, 1.5, 0x1d4a36);
    const fgStack: THREE.Mesh[] = [];
    for (let i = 0; i < 12; i++) { const c = box(0.3, 0.22, 0.3, mat(0x34d399, { metalness: 0.2 }), -0.45 + (i % 4) * 0.32, 0.72 + Math.floor(i / 8) * 0.24, -0.3 + Math.floor((i % 8) / 4) * 0.34, fgG); c.visible = false; fgStack.push(c); }

    type BeltRig = { id: string; pts: THREE.Vector3[]; segs: { mesh: THREE.Mesh; tex: THREE.CanvasTexture; m: THREE.MeshStandardMaterial }[]; key: string };
    const belts = new Map<string, BeltRig>();
    const stripe = stripeTexture();
    const buildBelt = (b: ConveyorBelt) => {
      const pts = toWorld(beltGrid(b));
      const rig: BeltRig = { id: b.id, pts, segs: [], key: b.to_node };
      for (let i = 0; i < pts.length - 1; i++) {
        const len = pts[i].distanceTo(pts[i + 1]);
        const tex = stripe.clone(); tex.needsUpdate = true; tex.repeat.set(len / 0.7, 1);
        const m = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.7, metalness: 0.3, transparent: true });
        const mesh = new THREE.Mesh(new THREE.BoxGeometry(len, 0.1, 0.46), m);
        mesh.position.copy(pts[i]).add(pts[i + 1]).multiplyScalar(0.5);
        mesh.position.y = 0.3; mesh.rotation.y = -Math.atan2(pts[i + 1].z - pts[i].z, pts[i + 1].x - pts[i].x);
        mesh.receiveShadow = true; mesh.castShadow = true; scene.add(mesh);
        for (const s of [-1, 1]) { const rail = box(len, 0.1, 0.05, mat(0x6b7a87), 0, 0.08, s * 0.25, mesh); rail.castShadow = false; }
        rig.segs.push({ mesh, tex, m });
      }
      belts.set(b.id, rig);
    };
    const clearBelt = (rig: BeltRig) => { rig.segs.forEach((s) => { scene.remove(s.mesh); s.mesh.geometry.dispose(); s.tex.dispose(); s.m.dispose(); }); belts.delete(rig.id); };

    // batches
    const batchMeshes = new Map<string, THREE.Mesh>();
    const batchGeo = new THREE.BoxGeometry(0.36, 0.26, 0.36);
    const tmp = new THREE.Vector3();

    // ---- interaction
    const ray = new THREE.Raycaster();
    const ndc = new THREE.Vector2();
    let down: [number, number] | null = null;
    const onDown = (e: PointerEvent) => { down = [e.clientX, e.clientY]; };
    const onUp = (e: PointerEvent) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) { down = null; return; }
      down = null;
      const r = renderer.domElement.getBoundingClientRect();
      ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ndc, camera);
      const hit = ray.intersectObjects([...rigs.values()].flatMap((g) => g.pick), false)[0];
      if (hit) live.current.onSelect(hit.object.userData.mid);
    };
    renderer.domElement.addEventListener("pointerdown", onDown);
    renderer.domElement.addEventListener("pointerup", onUp);

    // ---- camera focus
    const want = { target: HOME.target.clone(), dist: HOME.dist, follow: true };
    api.current = {
      refocus: () => {
        const { focusIds: ids, focusDistance: dist } = live.current;
        const pts = (ids ?? []).map((i) => worldOf(i)).filter((p): p is THREE.Vector3 => !!p);
        if (pts.length) { want.target.copy(pts.reduce((a, p) => a.add(p), new THREE.Vector3()).multiplyScalar(1 / pts.length)); want.dist = dist; }
        else { want.target.copy(HOME.target); want.dist = HOME.dist; }
        want.follow = true;
      },
    };
    controls.addEventListener("start", () => { want.follow = false; });

    let shown = -1;
    const applyInset = (w: number, h: number) => {
      const inset = Math.min(live.current.insetRight, w * 0.45);
      if (inset) camera.setViewOffset(w, h, inset / 2, 0, w, h); else camera.clearViewOffset();
      camera.updateProjectionMatrix();
      shown = inset;
    };
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      applyInset(w, h);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();

    // ---- loop
    let raf = 0, last = performance.now(), t = 0;
    const proj = new THREE.Vector3();
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const rawDt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const { snapshot: snap, selectedId: sel, highlight: hi, paused: pz } = live.current;
      if (Math.min(live.current.insetRight, el.clientWidth * 0.45) !== shown) applyInset(el.clientWidth, el.clientHeight);
      const dt = pz ? 0 : rawDt;
      t += dt;

      if (want.follow) {
        const k = 1 - Math.exp(-rawDt * 2.4);
        const dir = tmp.copy(camera.position).sub(controls.target).normalize();
        controls.target.lerp(want.target, k);
        const dist = camera.position.distanceTo(controls.target);
        camera.position.copy(controls.target).addScaledVector(dir, dist + (want.dist - dist) * k);
      }
      controls.update();

      // belts: add/replace by id, animate stripes, colour by state
      const seen = new Set<string>();
      for (const b of snap.conveyors) {
        seen.add(b.id);
        let rig = belts.get(b.id);
        if (rig && rig.key !== b.to_node) { clearBelt(rig); rig = undefined; }
        if (!rig) { buildBelt(b); rig = belts.get(b.id)!; rig.key = b.to_node; }
        const xover = b.line_id === "XOVER";
        for (const s of rig.segs) {
          s.tex.offset.x -= dt * 0.45 * (b.jammed ? 0 : b.speed || 1);
          s.m.opacity = xover && !b.active_route ? 0.28 : 1;
          s.m.emissive.setHex(b.jammed ? 0x7a1510 : xover && b.active_route ? 0x1b7a99 : 0x000000);
          s.m.emissiveIntensity = b.jammed ? 0.7 + Math.sin(t * 8) * 0.3 : 0.8;
        }
      }
      for (const rig of [...belts.values()]) if (!seen.has(rig.id)) clearBelt(rig);

      for (const [id, j] of junctions) {
        const jn = snap.junctions.find((x) => x.id === id);
        const active = !!jn && (jn.divert_a_to_b || jn.divert_b_to_a);
        j.m.emissive.setHex(active ? 0x1b9fd0 : 0x000000);
        j.m.emissiveIntensity = active ? 1.1 + Math.sin(t * 5) * 0.4 : 0;
      }

      // machines
      for (const [id, rig] of rigs) {
        const m: Machine | undefined = snap.machines.find((x) => x.id === id);
        if (!m) continue;
        const failed = m.status === "FAILED";
        const run = m.status === "RUNNING" || m.status === "OVERLOADED";
        rig.lightMat.color.setHex(STATUS_LIGHT[m.status] ?? 0x64748b);
        rig.lightMat.emissive.setHex(STATUS_LIGHT[m.status] ?? 0x64748b);
        rig.lightMat.emissiveIntensity = failed ? 1.2 + Math.sin(t * 9) * 1.1 : 1.6;
        rig.bodyMat.emissive.setHex(failed ? 0x8a1a12 : 0x000000);
        rig.bodyMat.emissiveIntensity = failed ? 0.35 + Math.sin(t * 4) * 0.2 : 0;
        if (rig.mover) {
          const mv = rig.mover;
          if (rig.kind === "smt") mv.position.x = run ? Math.sin(t * 2.2 + id.length) * 0.8 : mv.position.x;
          else if (rig.kind === "aoi") mv.position.x = run ? Math.sin(t * 1.6) * 0.7 : mv.position.x;
          else if (rig.kind === "press") mv.position.y = run ? 1.75 + (Math.sin(t * 3) * 0.5 + 0.5) * 0.35 : 1.9;
          else mv.rotation.y += run ? dt * 2 : 0;
        }
        rig.smoke.forEach((s, i) => {
          s.visible = failed;
          if (!failed) return;
          const ph = (t * 0.45 + i / rig.smoke.length) % 1;
          s.position.set(Math.sin(i * 2.1 + t) * 0.25 + (rig.kind === "oven" ? (i % 2 ? 0.55 : -0.55) : 0), 1.5 + ph * 2.4, -0.2 + Math.cos(i * 1.7) * 0.2);
          s.scale.setScalar(0.6 + ph * 1.4);
          (s.material as THREE.MeshBasicMaterial).opacity = 0.55 * (1 - ph);
        });
        const isHi = hi.includes(id), isSel = sel === id;
        rig.ring.visible = isHi || isSel;
        (rig.ring.material as THREE.MeshBasicMaterial).color.setHex(isHi ? 0xf2a93b : 0xffffff);
        (rig.ring.material as THREE.MeshBasicMaterial).opacity = isHi ? 0.45 + Math.sin(t * 4) * 0.4 : 0.8;
        rig.queue.forEach((q, i) => {
          q.visible = i < m.queue.length;
          (q.material as THREE.MeshStandardMaterial).color.setHex(m.queue.length > m.max_queue ? 0xef4444 : 0xf2a93b);
        });
        // label
        proj.set(rig.group.position.x, 2.7, rig.group.position.z).project(camera);
        const w = el.clientWidth, h = el.clientHeight;
        rig.label.style.transform = `translate(-50%,-100%) translate(${((proj.x + 1) / 2) * w}px, ${((1 - proj.y) / 2) * h}px)`;
        rig.label.style.opacity = proj.z < 1 ? "1" : "0";
        rig.label.className = `f3d-label ${failed ? "bad" : m.status === "OVERLOADED" ? "warn" : ""}${isSel ? " sel" : ""}`;
        const txt = `${id.split("-")[0]} · ${m.temperature_c.toFixed(0)}°C${failed ? " · OFFLINE" : ""}`;
        if (rig.label.textContent !== txt) rig.label.textContent = txt;
      }

      // batches on belts
      const alive = new Set<string>();
      for (const b of snap.batches) {
        if (b.location_type !== "conveyor") continue;
        const rig = belts.get(b.location_id);
        if (!rig) continue;
        alive.add(b.id);
        let mesh = batchMeshes.get(b.id);
        if (!mesh) {
          mesh = new THREE.Mesh(batchGeo, new THREE.MeshStandardMaterial({ color: SKU[b.sku] ?? 0x3b82f6, roughness: 0.35, metalness: 0.3 }));
          mesh.castShadow = true;
          along(rig.pts, b.progress, mesh.position);
          scene.add(mesh); batchMeshes.set(b.id, mesh);
        }
        const mm = mesh.material as THREE.MeshStandardMaterial;
        mm.color.setHex(b.status === "blocked" ? 0xef4444 : b.status === "rerouted" ? 0x38bdf8 : SKU[b.sku] ?? 0x3b82f6);
        mm.emissive.setHex(b.status === "blocked" ? 0x6a0f0a : 0x000000);
        along(rig.pts, b.progress, tmp);
        mesh.position.lerp(tmp.setY(0.54), 1 - Math.exp(-rawDt * 6));
      }
      for (const [id, mesh] of batchMeshes) if (!alive.has(id)) { scene.remove(mesh); (mesh.material as THREE.Material).dispose(); batchMeshes.delete(id); }

      fgStack.forEach((c, i) => { c.visible = i < Math.min(12, Math.floor(snap.metrics.completed_units / 12)); });
      qcBeam.position.z = Math.sin(t * 2.5) * 0.6;
      qcBeamMat.opacity = snap.qc.status === "ACTIVE" ? 0.55 : 0.15;

      renderer.render(scene, camera);
    };
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      renderer.domElement.removeEventListener("pointerdown", onDown);
      renderer.domElement.removeEventListener("pointerup", onUp);
      controls.dispose();
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.geometry) m.geometry.dispose();
        const mt = m.material as THREE.Material | THREE.Material[] | undefined;
        if (Array.isArray(mt)) mt.forEach((x) => x.dispose()); else mt?.dispose();
      });
      renderer.dispose();
      renderer.domElement.remove();
      labels.replaceChildren();
      api.current = null;
    };
  }, []);

  return (
    <div className={`f3d ${className}`}>
      <div ref={host} className="f3d-canvas" aria-label="3D factory floor. Drag to orbit, scroll to zoom, click a machine to inspect it." role="img" />
      <div ref={labelHost} className="f3d-labels" />
      <div className="f3d-hint">Drag to orbit · scroll to zoom · right-drag to pan · click a machine</div>
    </div>
  );
}

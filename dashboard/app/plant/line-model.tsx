"use client";

import React, { useEffect, useRef } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { ShaderPass } from "three/examples/jsm/postprocessing/ShaderPass.js";
import { Reflector } from "three/examples/jsm/objects/Reflector.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { RectAreaLightUniformsLib } from "three/examples/jsm/lights/RectAreaLightUniformsLib.js";
import type { Batch, FactorySnapshot } from "../factory-types";
import {
  MACHINE_AT, MODEL_PREFIX, PALLETS, PALLET_SLOTS, beltMotion, beltPath, floorStatus, lampOf, machineLabel,
  machineMoves, palletSlot, placeAll, pointAlong, type P2,
} from "./line-live";

/**
 * The Blender model of the line (blender/: fs_build.py, exported by fs_export_web.py), driven live by the plant.
 * Nothing here is scripted: every frame shows the snapshot the Control API streams (line-live.ts maps it onto
 * the model). Batches travel the belts, queue and pile up in front of a stopped machine; belts stop when they back
 * up or the clock stops; a failed machine freezes with its stack light red (and smokes if it overheated); the
 * crossovers light up and the reroute sign comes up while traffic is diverted.
 * The .glb carries the meshes and materials; factorysim-fx.json the material values glTF cannot hold (emission
 * colours), belt directions and the overview camera.
 */
const GLB = "/models/factorysim-line.glb?v=20261206g";
const FX = "/models/factorysim-fx.json";
/** Blender emission strengths are in its own units; three with bloom needs about a third of them. */
const EMIT = 0.3;
/** Totes are drawn smaller than in the film so a full belt (engine spacing 0.16 of its length) does not overlap. */
const TOTE = 0.75;
const TOTE_H = 0.55 * TOTE;
const BELT_TOP = 0.9;
/** Visual belt speed in m/s at clock speed 1 (the stripes; batches move by the engine's ticks). */
const BELT_V = 1.1;

type Keys = [number, number][];
type MatFx = { static?: { emissive: number[]; color: number[] }; emissiveIntensity?: Keys };
type Shot = { name: string; frame: number; position: number[]; target: number[] | null; lens: number };
type Fx = {
  materials: Record<string, MatFx>; belts: Record<string, Record<string, Keys>>;
  belt_objects: Record<string, { material: string; axis: "x" | "y" }>; shots: Shot[];
};

/** Blender Z-up (x, y, z) to three/glTF Y-up. */
const b2t = (v: number[]) => new THREE.Vector3(v[0], v[2], -v[1]);
/** Floor-plan point at a height. */
const at = (p: P2, h: number, out = new THREE.Vector3()) => out.set(p[0], h, -p[1]);
const toteY = (layer: number) => BELT_TOP + TOTE_H / 2 + layer * TOTE_H;

function beltTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 64; c.height = 8;
  const g = c.getContext("2d")!;
  g.fillStyle = "#08090b"; g.fillRect(0, 0, 64, 8);
  g.fillStyle = "#3a3f47"; g.fillRect(56, 0, 8, 8);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function floorTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d")!;
  g.fillStyle = "#12161c"; g.fillRect(0, 0, 256, 256);
  g.fillStyle = "#4a525c"; g.fillRect(0, 0, 256, 4); g.fillRect(0, 0, 4, 256); // light grout lines, as in the Blender floor
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

const maxKey = (k?: Keys) => (k && k.length ? Math.max(...k.map((p) => p[1])) : null);
const ease = (k: number) => (k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2);

export type LineModelProps = {
  /** The live plant; null while none is attached (the model then shows the line idle). */
  snapshot: FactorySnapshot | null;
  selectedId?: string | null;
  onSelect?: (machineId: string) => void;
};

export default function LineModel({ snapshot, selectedId = null, onSelect }: LineModelProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const labelHost = useRef<HTMLDivElement | null>(null);
  const live = useRef({ snapshot, selectedId, onSelect });
  live.current = { snapshot, selectedId, onSelect };
  const [ui, setUi] = React.useState({ loaded: 0, ready: false, error: "" });

  useEffect(() => {
    const el = host.current!;
    const labelsEl = labelHost.current!;
    let disposed = false;
    let raf = 0;
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
    renderer.toneMapping = THREE.AgXToneMapping;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#05070b");
    scene.fog = new THREE.Fog("#05070b", 95, 170);
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environmentIntensity = 0.22;

    const camera = new THREE.PerspectiveCamera(32, 16 / 9, 0.3, 400);
    camera.position.set(2, 30, 48);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(8, 0, 0);
    controls.maxPolarAngle = Math.PI * 0.48;
    controls.minDistance = 6;
    controls.maxDistance = 120;

    // Simple neutral factory light; stack lamps carry the machine status colour.
    RectAreaLightUniformsLib.init();
    for (const y of [4.5, -4.5]) {
      const strip = new THREE.RectAreaLight("#f4f1eb", 2.0, 76, 3.0);
      strip.position.set(10, 9, -y);
      strip.lookAt(10, 0, -y);
      scene.add(strip);
    }
    const key = new THREE.DirectionalLight("#f1eee8", 0.9);
    key.position.set(-20, 30, 25);
    scene.add(key, new THREE.HemisphereLight("#727a80", "#1b1c1c", 1.0));
    const surround = new THREE.RectAreaLight("#c3d4e2", 0.9, 72, 7);
    surround.position.set(10, 9, -18);
    surround.lookAt(10, 0, 0);
    scene.add(surround);
    // two alarm lights, parked dark; moved over failed machines (a fixed light count keeps shaders compiled)
    const alarms = [0, 1].map(() => {
      const l = new THREE.PointLight("#ff2a14", 0, 16, 1.4);
      l.position.set(0, -20, 0);
      scene.add(l);
      return l;
    });

    // Sealed-concrete tiles sit over a restrained floor reflection.
    const tiles = floorTexture();
    tiles.repeat.set(96 / 2, 40 / 2); // 2 m tiles
    const mirror = new Reflector(new THREE.PlaneGeometry(96, 40), {
      textureWidth: 1024, textureHeight: 512, color: new THREE.Color("#7b848e"), clipBias: 0.003,
    });
    mirror.rotation.x = -Math.PI / 2;
    mirror.position.set(10, -0.006, 0);
    mirror.renderOrder = -1;
    scene.add(mirror);
    const epoxy = new THREE.Mesh(new THREE.PlaneGeometry(96, 40), new THREE.MeshStandardMaterial({
      map: tiles, color: "#c4c8cd", roughness: 0.48, metalness: 0.02, transparent: true,
      opacity: 0.68, depthWrite: false, envMapIntensity: 0.12,
    }));
    epoxy.rotation.x = -Math.PI / 2;
    epoxy.position.set(10, 0.002, 0);
    scene.add(epoxy);

    const composer = new EffectComposer(renderer);
    composer.addPass(new RenderPass(scene, camera));
    // clear-coat glTF materials can shade NaN at grazing angles and bloom would spread it: scrub before blooming
    composer.addPass(new ShaderPass({
      uniforms: { tDiffuse: { value: null } },
      vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
      fragmentShader: `uniform sampler2D tDiffuse; varying vec2 vUv;
        void main() { vec4 c = texture2D(tDiffuse, vUv);
          if (any(isnan(c)) || any(isinf(c))) c = vec4(0.0, 0.0, 0.0, 1.0);
          gl_FragColor = vec4(min(c.rgb, vec3(16.0)), c.a); }`,
    }));
    composer.addPass(new UnrealBloomPass(new THREE.Vector2(1024, 576), 0.08, 0.25, 1.4));
    composer.addPass(new OutputPass());

    /** Frame the whole line (infeed to pallets) from above the LINE-B side, whatever the panel's shape. */
    const VIEW_DIR = new THREE.Vector3(-0.22, 0.78, 1).normalize();
    const LINE_BOX = new THREE.Box3(new THREE.Vector3(-31, 0, -6.5), new THREE.Vector3(48, 3, 6.5));
    const frameOverview = () => {
      camera.fov = 30;
      camera.updateProjectionMatrix();
      const centre = LINE_BOX.getCenter(new THREE.Vector3());
      const corners = [0, 1, 2, 3, 4, 5, 6, 7].map((i) => new THREE.Vector3(
        i & 1 ? LINE_BOX.max.x : LINE_BOX.min.x, i & 2 ? LINE_BOX.max.y : LINE_BOX.min.y, i & 4 ? LINE_BOX.max.z : LINE_BOX.min.z));
      // distance where every corner of the box is inside the view (small margin), by bisection
      const fits = (d: number) => {
        camera.position.copy(centre).addScaledVector(VIEW_DIR, d);
        camera.lookAt(centre);
        camera.updateMatrixWorld();
        return corners.every((c) => { const p = c.clone().project(camera); return Math.abs(p.x) < 0.98 && Math.abs(p.y) < 0.94 && p.z < 1; });
      };
      let lo = 10, hi = 400;
      for (let i = 0; i < 30; i++) { const mid = (lo + hi) / 2; if (fits(mid)) hi = mid; else lo = mid; }
      fits(hi);
      controls.target.copy(centre);
    };
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h);
      composer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      if (!userMoved) frameOverview();
    };
    let userMoved = false;
    controls.addEventListener("start", () => { userMoved = true; });
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(el);

    // ---------------------------------------------------------------- rigs filled once the model is in
    type Lamp = { mat: THREE.MeshStandardMaterial; on: number };
    type MachineRig = {
      id: string; lamps: Partial<Record<"G" | "A" | "R", Lamp>>; plinth: THREE.MeshStandardMaterial | null; plinthColor: THREE.Color;
      label: HTMLDivElement; phase: number;
    };
    type Part = {
      obj: THREE.Object3D; machine: string; kind: "position" | "quaternion" | "scale";
      base: THREE.Vector3; min: number[]; max: number[]; q0: THREE.Quaternion; axis: THREE.Vector3 | null;
    };
    type BeltRig = { name: string; tex: THREE.Texture; dir: number };
    type Tote = {
      obj: THREE.Object3D; belt: string | null; path: P2[] | null; fromP: number; toP: number;
      from: THREE.Vector3; to: THREE.Vector3; t0: number; dur: number;
    };
    const machines = new Map<string, MachineRig>();
    const parts: Part[] = [];
    const belts: BeltRig[] = [];
    const totes = new Map<string, Tote>();
    const templates = new Map<string, THREE.Object3D>();
    const pallet: THREE.Object3D[] = [];
    const pops: { obj: THREE.Object3D; group: "alert" | "warn" | "reroute"; s: number }[] = [];
    const crossLeds: { mat: THREE.MeshStandardMaterial; on: number; belt: string }[] = [];
    const smoke: { obj: THREE.Object3D; mat: THREE.MeshStandardMaterial; base: number }[] = [];
    let m2Heat: Lamp | null = null, m2Beacon: Lamp | null = null, qcLamp: Lamp | null = null;
    let lastSnap: FactorySnapshot | null = null;
    const pickables: THREE.Object3D[] = [];

    Promise.all([
      fetch(FX).then((r) => { if (!r.ok) throw new Error(`fx ${r.status}`); return r.json() as Promise<Fx>; }),
      new GLTFLoader().loadAsync(GLB, (e) => e.total && setUi((u) => ({ ...u, loaded: Math.round((e.loaded / e.total) * 100) }))),
    ]).then(([fx, gltf]) => {
      if (disposed) return;
      const root = gltf.scene;
      const stripe = beltTexture();
      const beltByMat = new Map(Object.entries(fx.belt_objects).map(([obj, b]) => [b.material, { ...b, obj }]));
      const lampOf3 = (mat: THREE.MeshStandardMaterial): Lamp => {
        const f = fx.materials[mat.name];
        if (f?.static && mat.emissive) mat.emissive.setRGB(f.static.emissive[0], f.static.emissive[1], f.static.emissive[2], THREE.LinearSRGBColorSpace);
        const on = (maxKey(f?.emissiveIntensity) ?? mat.emissiveIntensity / EMIT) * EMIT;
        return { mat, on: Math.max(on, 0.5) };
      };

      root.traverse((o) => {
        const mesh = o as THREE.Mesh;
        if (!mesh.isMesh) return;
        const list = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        list.forEach((raw) => {
          const mat = raw as THREE.MeshStandardMaterial;
          if (mat.userData.prepared) return;
          mat.userData.prepared = true;
          if (mat.emissiveIntensity !== undefined && !fx.materials[mat.name]) mat.emissiveIntensity *= EMIT;
          const phys = mat as THREE.MeshPhysicalMaterial;
          if (phys.isMeshPhysicalMaterial && phys.anisotropy) phys.anisotropy = 0;
        });
        if (o.name === "SM_FloorSlab") o.visible = false; // replaced by the satin tile floor
        const belt = beltByMat.get((list[0] as THREE.Material).name);
        if (belt && o.name === belt.obj.replace(/\./g, "")) {
          // UVs from the belt's own axis (metres), so stripes scroll along it
          const pos = mesh.geometry.attributes.position;
          const uv = new Float32Array(pos.count * 2);
          for (let i = 0; i < pos.count; i++) {
            uv[i * 2] = belt.axis === "x" ? pos.getX(i) : -pos.getZ(i);
            uv[i * 2 + 1] = belt.axis === "x" ? pos.getZ(i) : pos.getX(i);
          }
          mesh.geometry.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
          const tex = stripe.clone();
          tex.needsUpdate = true;
          tex.repeat.set(1 / 0.52, 1);
          mesh.material = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.5, metalness: 0.1 });
          // the film's scroll keys say which way the belt was modelled to run
          const k = fx.belts[belt.material]?.[belt.axis === "x" ? "0" : "1"];
          const dir = k && k.length > 1 ? Math.sign(k[k.length - 1][1] - k[0][1]) || 1 : 1;
          belts.push({ name: o.name.replace(/^SM_Belt_/, "").replace(/_Top$/, ""), tex, dir });
        }
      });

      // per-object materials for things that change on their own (each machine's plinth, each crossover strip)
      root.traverse((o) => {
        const mesh = o as THREE.Mesh;
        if (!mesh.isMesh) return;
        if (/^LED_Belt_CX/.test(o.name)) {
          const mat = (mesh.material as THREE.MeshStandardMaterial).clone();
          mesh.material = mat;
          crossLeds.push({ mat, on: mat.emissiveIntensity, belt: /23/.test(o.name) ? "C-X23" : "C-X12" });
        }
      });

      // machines: stack lamps, plinth LED, label
      for (const [prefix, id] of Object.entries(MODEL_PREFIX)) {
        const lamps: MachineRig["lamps"] = {};
        let plinth: THREE.MeshStandardMaterial | null = null;
        root.traverse((o) => {
          const mesh = o as THREE.Mesh;
          if (!mesh.isMesh) return;
          const m = /^SM_(M\d)_Lamp([GAR])$/.exec(o.name);
          if (m && m[1] === prefix) lamps[m[2] as "G" | "A" | "R"] = lampOf3(mesh.material as THREE.MeshStandardMaterial);
          if (o.name === `LED_Plinth_${prefix}`) {
            plinth = (mesh.material as THREE.MeshStandardMaterial).clone();
            mesh.material = plinth;
          }
          if (new RegExp(`^SM_${prefix}_`).test(o.name)) { o.userData.machine = id; pickables.push(o); }
        });
        const label = document.createElement("div");
        label.className = "lm-label";
        label.addEventListener("click", () => live.current.onSelect?.(id));
        labelsEl.appendChild(label);
        const p = plinth as THREE.MeshStandardMaterial | null;
        machines.set(id, { id, lamps, plinth: p, plinthColor: p ? p.emissive.clone() : new THREE.Color(), label, phase: 0 });
      }
      const matNamed = (name: string) => {
        let found: THREE.MeshStandardMaterial | null = null;
        root.traverse((o) => {
          const mesh = o as THREE.Mesh;
          if (!found && mesh.isMesh && (mesh.material as THREE.Material).name === name) found = mesh.material as THREE.MeshStandardMaterial;
        });
        return found as THREE.MeshStandardMaterial | null;
      };
      const heat = matNamed("MAT_M2_Heat"), beacon = matNamed("MAT_M2_Beacon"), qc = matNamed("MAT_QC1_LampG");
      m2Heat = heat && lampOf3(heat); m2Beacon = beacon && lampOf3(beacon); qcLamp = qc && lampOf3(qc);

      // moving machine parts: their film tracks give the axis and travel; the live plant decides when they move
      for (const clip of gltf.animations) {
        const owner = /^SM_(M\d)_/.exec(clip.name);
        if (!owner || !MODEL_PREFIX[owner[1]]) continue;
        for (const track of clip.tracks) {
          const [nodeName, prop] = [track.name.slice(0, track.name.lastIndexOf(".")), track.name.slice(track.name.lastIndexOf(".") + 1)];
          const obj = root.getObjectByName(nodeName);
          if (!obj || !["position", "quaternion", "scale"].includes(prop)) continue;
          const n = prop === "quaternion" ? 4 : 3;
          const v = track.values;
          const min = Array(n).fill(Infinity), max = Array(n).fill(-Infinity);
          for (let i = 0; i < v.length; i++) { min[i % n] = Math.min(min[i % n], v[i]); max[i % n] = Math.max(max[i % n], v[i]); }
          const part: Part = {
            obj, machine: MODEL_PREFIX[owner[1]], kind: prop as Part["kind"], base: (prop === "scale" ? obj.scale : obj.position).clone(),
            min, max, q0: obj.quaternion.clone(), axis: null,
          };
          if (prop === "quaternion") {
            const q0 = new THREE.Quaternion(v[0], v[1], v[2], v[3]);
            let best = 0, axis: THREE.Vector3 | null = null;
            for (let i = 4; i < v.length; i += 4) {
              const rel = q0.clone().invert().multiply(new THREE.Quaternion(v[i], v[i + 1], v[i + 2], v[i + 3]));
              const s = Math.hypot(rel.x, rel.y, rel.z);
              if (s > best) { best = s; axis = new THREE.Vector3(rel.x, rel.y, rel.z).normalize(); }
            }
            if (!axis || best < 1e-3) continue;
            part.q0 = q0; part.axis = axis;
          }
          parts.push(part);
        }
      }

      // the film's batches become templates (one per SKU); the plant's batches are clones of them
      root.traverse((o) => {
        if (!/^SM_Batch_\d+$/.test(o.name)) return;
        o.visible = false;
        let sku = "";
        o.traverse((c) => {
          const m = ((c as THREE.Mesh).material as THREE.Material | undefined)?.name ?? "";
          const hit = /^MAT_Batch_(.+)$/.exec(m);
          if (hit) sku = hit[1];
        });
        if (sku && !templates.has(sku)) templates.set(sku, o);
      });
      // alarm signs pop up from scale 0; smoke puffs are driven per failed machine
      root.traverse((o) => {
        if (/^SM_Alert_(Board|Text|Sub)$/.test(o.name)) pops.push({ obj: o, group: "alert", s: 0 });
        if (o.name === "SM_Warn_Text") pops.push({ obj: o, group: "warn", s: 0 });
        if (/^SM_Recovery_(Board|Text|Posts)$/.test(o.name)) pops.push({ obj: o, group: "reroute", s: 0 });
        const mesh = o as THREE.Mesh;
        if (/^SM_Smoke_\d+$/.test(o.name) && mesh.isMesh) {
          const mat = mesh.material as THREE.MeshStandardMaterial;
          mat.transparent = true; mat.depthWrite = false; mat.opacity = 0;
          // the film's dark smoke disappears against the dark hall: lighter, with the alarm's red in it
          mat.color.set("#8a8f96"); mat.emissive.set("#5a140c"); mat.emissiveIntensity = 0.5; mat.roughness = 1;
          smoke.push({ obj: o, mat, base: o.scale.x || 0.5 });
          o.visible = false;
        }
      });
      // finished-goods pallets: one tote per completed batch
      let palletTop = 0.3;
      root.traverse((o) => { if (/^SM_PalletSlats/.test(o.name)) palletTop = Math.max(palletTop, new THREE.Box3().setFromObject(o).max.y); });
      const skuCycle = [...templates.values()];
      for (let i = 0; i < PALLET_SLOTS && skuCycle.length; i++) {
        const s = palletSlot(i);
        const c = skuCycle[i % skuCycle.length].clone();
        c.scale.setScalar(TOTE);
        c.position.set(PALLETS[s.pallet][0] + s.dx, palletTop + TOTE_H / 2 + s.layer * TOTE_H, -(PALLETS[s.pallet][1] + s.dy));
        c.visible = false;
        scene.add(c);
        pallet.push(c);
      }

      scene.add(root);
      if (!userMoved) frameOverview();
      setUi((u) => ({ ...u, ready: true }));
    }).catch((e) => !disposed && setUi((u) => ({ ...u, error: e instanceof Error ? e.message : String(e) })));

    // ---------------------------------------------------------------- plant state -> totes
    const tmp = new THREE.Vector3();
    const syncTotes = (snap: FactorySnapshot, now: number) => {
      const dur = Math.min(1.6, 0.9 / Math.max(0.25, snap.speed_multiplier || 1));
      const alive = new Set<string>();
      const places = placeAll(snap);
      for (const b of snap.batches as Batch[]) {
        const p = places.get(b.id);
        if (!p) continue;
        alive.add(b.id);
        const target = at(p.at, toteY(p.layer));
        let t = totes.get(b.id);
        if (!t) {
          const tpl = templates.get(b.sku) ?? templates.values().next().value;
          if (!tpl) continue;
          const obj = tpl.clone();
          obj.visible = true;
          obj.scale.setScalar(TOTE);
          obj.position.copy(target);
          scene.add(obj);
          t = { obj, belt: null, path: null, fromP: 0, toP: 0, from: target.clone(), to: target.clone(), t0: now, dur };
          totes.set(b.id, t);
        }
        const conveyor = p.belt ? snap.conveyors.find((c) => c.id === p.belt) : undefined;
        const sameBelt = !!p.belt && t.belt === p.belt && p.progress >= t.toP;
        t.from.copy(t.obj.position);
        t.fromP = sameBelt ? t.fromP + (t.toP - t.fromP) * ease(Math.min(1, (now - t.t0) / t.dur)) : 0;
        t.toP = p.progress;
        t.path = sameBelt && conveyor ? beltPath(conveyor) : null;
        t.belt = p.belt;
        t.to.copy(target);
        t.t0 = now;
        t.dur = dur;
      }
      for (const [id, t] of totes) {
        if (alive.has(id)) continue;
        scene.remove(t.obj);
        totes.delete(id);
      }
    };

    // ---------------------------------------------------------------- picking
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
      const hit = ray.intersectObjects(pickables, false)[0];
      let o: THREE.Object3D | null = hit?.object ?? null;
      while (o && !o.userData.machine) o = o.parent;
      if (o) live.current.onSelect?.(o.userData.machine as string);
    };
    renderer.domElement.addEventListener("pointerdown", onDown);
    renderer.domElement.addEventListener("pointerup", onUp);
    const onDbl = () => { userMoved = false; frameOverview(); };
    renderer.domElement.addEventListener("dblclick", onDbl);

    // ---------------------------------------------------------------- loop
    const clock = new THREE.Clock();
    let t = 0;
    const proj = new THREE.Vector3();
    const q = new THREE.Quaternion();
    const loop = () => {
      raf = requestAnimationFrame(loop);
      const dt = Math.min(clock.getDelta(), 0.1);
      t += dt;
      const now = t;
      const { snapshot: snap, selectedId: sel } = live.current;
      const running = !!snap?.running;
      const speed = Math.min(4, snap?.speed_multiplier || 1);
      if (snap && snap !== lastSnap && templates.size) { syncTotes(snap, now); lastSnap = snap; }

      // totes: glide to where the engine put them (along the belt when they stayed on it)
      for (const tote of totes.values()) {
        const k = ease(Math.min(1, (now - tote.t0) / tote.dur));
        if (tote.path) at(pointAlong(tote.path, tote.fromP + (tote.toP - tote.fromP) * k), tote.to.y, tote.obj.position);
        else tote.obj.position.lerpVectors(tote.from, tote.to, k);
      }

      // belts
      for (const b of belts) {
        const m = snap ? beltMotion(b.name, snap) : 0;
        if (m) b.tex.offset.x += (m * b.dir * dt * BELT_V * speed) / 0.52;
      }
      for (const led of crossLeds) {
        const c = snap?.conveyors.find((x) => x.id === led.belt);
        const want = c?.active_route ? led.on * (1 + 0.35 * Math.sin(t * 5)) : led.on * 0.1;
        led.mat.emissiveIntensity += (want - led.mat.emissiveIntensity) * Math.min(1, dt * 6);
      }

      // machines: lamps, plinth, label; parts move only while the machine works
      const failed: string[] = [];
      const width = el.clientWidth, height = el.clientHeight;
      for (const rig of machines.values()) {
        const m = snap?.machines.find((x) => x.id === rig.id);
        const lamp = m ? lampOf(m) : "off";
        const blink = 0.5 + 0.5 * Math.sign(Math.sin(t * 9));
        const set = (k: "G" | "A" | "R", on: boolean, b = 1) => { const l = rig.lamps[k]; if (l) l.mat.emissiveIntensity = on ? l.on * b : l.on * 0.03; };
        set("G", lamp === "green");
        set("A", lamp === "amber");
        set("R", lamp === "red", blink);
        if (m && machineMoves(m, running)) rig.phase += dt * speed;
        if (m?.status === "FAILED") failed.push(rig.id);
        if (rig.plinth) {
          if (m?.status === "FAILED") rig.plinth.emissive.setRGB(1, 0.05, 0.02).multiplyScalar(0.6 + 0.4 * Math.sin(t * 6));
          else rig.plinth.emissive.copy(rig.plinthColor);
        }
        if (m) {
          const [x, y] = MACHINE_AT[rig.id];
          proj.set(x, 5.2, -y).project(camera);
          rig.label.style.transform = `translate(-50%,-100%) translate(${((proj.x + 1) / 2) * width}px, ${((1 - proj.y) / 2) * height}px)`;
          rig.label.style.display = proj.z < 1 ? "" : "none";
          const lab = machineLabel(m);
          const cls = `lm-label ${lab.tone}${sel === rig.id ? " sel" : ""}`;
          if (rig.label.className !== cls) rig.label.className = cls;
          if (rig.label.textContent !== lab.text) rig.label.textContent = lab.text;
        } else rig.label.style.display = "none";
      }
      const m2 = snap?.machines.find((x) => x.id === "M2-REFLOW-A");
      for (const p of parts) {
        const rig = machines.get(p.machine)!;
        if (p.kind === "quaternion" && p.axis) {
          p.obj.quaternion.copy(p.q0).multiply(q.setFromAxisAngle(p.axis, rig.phase * 7));
        } else if (p.kind === "scale") {
          // M2's temperature gauge follows the oven's temperature
          const heat = m2 ? THREE.MathUtils.clamp((m2.temperature_c - m2.nominal_temp_c) / (m2.temp_limit_c + 8 - m2.nominal_temp_c), 0, 1) : 0;
          for (let c = 0; c < 3; c++) if (p.max[c] - p.min[c] > 0.01) p.obj.scale.setComponent(c, p.min[c] + (p.max[c] - p.min[c]) * heat);
        } else {
          for (let c = 0; c < 3; c++) {
            const range = p.max[c] - p.min[c];
            const v = range > 0.02 ? p.min[c] + range * (0.5 - 0.5 * Math.cos(rig.phase * [1.7, 2.9, 2.3][c] + c)) : p.base.getComponent(c);
            p.obj.position.setComponent(c, v);
          }
        }
      }
      if (m2Heat) m2Heat.mat.emissiveIntensity = m2Heat.on * (!m2 ? 0 : m2.status === "FAILED" ? 0.6 + 0.4 * Math.sin(t * 5) : machineMoves(m2, running) ? 1 : 0.35);
      const m2Hot = !!m2 && (m2.status === "FAILED" || m2.temperature_c > m2.temp_limit_c - 4);
      if (m2Beacon) m2Beacon.mat.emissiveIntensity = m2Hot ? m2Beacon.on * (Math.sin(t * 8) > 0 ? 1 : 0.05) : 0;
      if (qcLamp) qcLamp.mat.emissiveIntensity = running ? qcLamp.on : qcLamp.on * 0.2;

      // alarm lights and smoke over failed machines
      alarms.forEach((l, i) => {
        const id = failed[i];
        if (!id) { l.intensity = 0; l.position.y = -20; return; }
        const [x, y] = MACHINE_AT[id];
        l.position.set(x, 4.2, -y);
        l.intensity = 26 * (0.55 + 0.45 * Math.sin(t * 6));
      });
      const smoking = failed.filter((id) => snap?.machines.find((m) => m.id === id)?.failure_mode === "overheat").slice(0, 2);
      smoke.forEach((s, i) => {
        const id = smoking.length ? smoking[i % smoking.length] : null;
        if (!id) { s.obj.visible = false; return; }
        const [x, y] = MACHINE_AT[id];
        const ph = (t * 0.18 + (i * 0.618) % 1) % 1;
        s.obj.visible = true;
        s.obj.position.set(x + Math.sin(i * 2.3 + t * 0.4) * (0.6 + ph * 1.4), 3.4 + ph * 5, -y + Math.cos(i * 1.7) * (0.4 + ph));
        s.obj.scale.setScalar(s.base * (0.6 + ph * 2.2));
        s.mat.opacity = 0.62 * (1 - ph) * Math.min(1, ph * 8);
      });

      // signs: overheat alarm on M2, temperature warning before it trips, reroute sign while C-X12 carries traffic
      const show = {
        alert: !!m2 && m2.status === "FAILED" && m2.failure_mode === "overheat",
        warn: !!m2 && m2.status !== "FAILED" && m2.temperature_c > m2.temp_limit_c - 4,
        reroute: !!snap?.conveyors.find((c) => c.id === "C-X12")?.active_route,
      };
      for (const p of pops) {
        p.s += ((show[p.group] ? 1 : 0) - p.s) * Math.min(1, dt * 7);
        p.obj.scale.setScalar(Math.max(0.001, p.s));
      }

      // finished goods
      const done = snap?.metrics.completed_batches ?? 0;
      pallet.forEach((c, i) => { c.visible = i < Math.min(PALLET_SLOTS, done); });

      controls.update();
      composer.render();
    };
    loop();
    if (process.env.NODE_ENV !== "production") (window as unknown as Record<string, unknown>).__lineModel = { renderer, scene, camera, controls, totes };

    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      ro.disconnect();
      renderer.domElement.removeEventListener("pointerdown", onDown);
      renderer.domElement.removeEventListener("pointerup", onUp);
      renderer.domElement.removeEventListener("dblclick", onDbl);
      controls.dispose();
      composer.dispose();
      mirror.dispose();
      pmrem.dispose();
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) {
          m.geometry?.dispose();
          (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => x?.dispose());
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
      labelsEl.replaceChildren();
      void tmp;
    };
  }, []);

  const status = floorStatus(snapshot);
  return (
    <div className="line-model">
      <div className="line-model-stage" ref={host}>
        {!ui.ready && (
          <div className="line-model-loading">
            {ui.error ? `Could not load the model: ${ui.error}` : `Loading the 3D model… ${ui.loaded}%`}
          </div>
        )}
        <div className="lm-labels" ref={labelHost} />
        {ui.ready && <div className={`line-model-phase ${status.tone}`}><i />{status.label}</div>}
        {ui.ready && <div className="line-model-hint">Drag to orbit · scroll to zoom · double-click to reset · click a machine</div>}
      </div>
    </div>
  );
}

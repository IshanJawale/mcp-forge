"use client";

import React, { useEffect, useRef } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { ShaderPass } from "three/examples/jsm/postprocessing/ShaderPass.js";
import { Reflector } from "three/examples/jsm/objects/Reflector.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { RectAreaLightUniformsLib } from "three/examples/jsm/lights/RectAreaLightUniformsLib.js";
import type { Theme } from "../theme";
import { BEATS, beatAt } from "./story";

/**
 * The landing page's scroll-driven 3D line. The same Blender model as the Mission/Plant view (line-model.tsx), but
 * here the recorded film of the factory scenario (1800 frames at 24 fps) is scrubbed by the page's scroll.
 *
 * Story mapping (story.ts): `progress` 0..1 -> `beatAt` -> beat + local 0..1. Per frame we aim for
 *  - film frame   = lerp(beat.film, local)               (mixer time + material/belt/light keys from factorysim-fx.json)
 *  - blueprint    = lerp(beat.blueprint, smoothstep(local)) (1 = edges only, 0 = rendered; solids fade, edges come up)
 *  - camera       = the beat's shot, eased in from the previous beat's final pose over the first 45 % of the beat,
 *                   then swung around its target by beat.orbit * local degrees.
 * Every target is damped (exponential smoothing), so fast, jumping or reversed scrolling still glides.
 * The page owns CSS, so everything here is inline; the stage fills its parent (position absolute, inset 0).
 */
export type LineStageProps = {
  /** 0..1 through the pinned story section (story.ts BEATS). */
  progress: number;
  theme: Theme;
  /** Download progress of the model, 0..100. */
  onLoadProgress?: (pct: number) => void;
  /** Called once the model is in and the first frame is drawn. */
  onReady?: () => void;
};

const GLB = "/models/factorysim-line.glb?v=20261206g";
const FX = "/models/factorysim-fx.json";
/** Blender emission strengths are in its own units; three with bloom needs about a third of them. */
const EMIT = 0.3;
/** Belt stripe period in metres. */
const BELT_PERIOD = 0.52;
/** Seconds the camera and blueprint take to settle (time constants); the film frame is a touch slower. */
const TAU_CAM = 0.15;
const TAU_FRAME = 0.24;
/** Theme transition time constant (about 0.4 s to settle). */
const TAU_THEME = 0.13;
/** Share of a beat spent easing from the previous beat's shot. */
const BLEND = 0.45;

type Keys = [number, number][];
type MatFx = {
  static?: { emissive: number[]; color: number[] };
  emissive?: Keys[]; color?: Keys[]; emissiveIntensity?: Keys; opacity?: Keys;
};
type FxLight = {
  name: string; type: "POINT" | "SPOT"; color: number[]; position: number[]; direction: number[];
  energy: Keys; angle: number | null;
};
type Shot = { name: string; frame: number; position: number[]; target: number[] | null; lens: number };
type Fx = {
  fps: number; materials: Record<string, MatFx>; belts: Record<string, Record<string, Keys>>;
  belt_objects: Record<string, { material: string; axis: "x" | "y" }>; lights: FxLight[]; shots: Shot[];
};
type Pose = { pos: THREE.Vector3; target: THREE.Vector3; lens: number };

/** Blender Z-up (x, y, z) to three/glTF Y-up. */
const b2t = (v: number[]) => new THREE.Vector3(v[0], v[2], -v[1]);
const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);
const lerp = (a: number, b: number, k: number) => a + (b - a) * k;
const smoothstep = (k: number) => { const x = clamp01(k); return x * x * (3 - 2 * x); };
const easeInOut = (k: number) => (k < 0.5 ? 4 * k * k * k : 1 - (-2 * k + 2) ** 3 / 2);

/** Piecewise-linear value of Blender keys `[[frame, value], ...]` at a frame (binary search; null when no keys). */
function sample(keys: Keys | undefined, f: number): number | null {
  if (!keys?.length) return null;
  if (f <= keys[0][0]) return keys[0][1];
  const last = keys.length - 1;
  if (f >= keys[last][0]) return keys[last][1];
  let lo = 0, hi = last;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (keys[mid][0] < f) lo = mid; else hi = mid; }
  const [f0, v0] = keys[lo], [f1, v1] = keys[hi];
  return f1 === f0 ? v1 : v0 + ((v1 - v0) * (f - f0)) / (f1 - f0);
}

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

/** Neutral grey tiles with darker seams; the epoxy material's colour tints it per theme (dark or warm light). */
function floorTexture(maxAniso: number): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d")!;
  g.fillStyle = "#bdbdbd"; g.fillRect(0, 0, 256, 256);
  g.fillStyle = "#ffffff"; g.fillRect(0, 0, 256, 4); g.fillRect(0, 0, 4, 256); // light grout lines, as in the Blender floor
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = Math.min(8, maxAniso);
  return t;
}

/** Khronos PBR Neutral tone mapping on a linear colour (what three's NeutralToneMapping does at exposure 1). */
function neutralTone(c: number[]): number[] {
  const x = Math.min(c[0], c[1], c[2]);
  const off = x < 0.08 ? x - 6.25 * x * x : 0.04;
  const r = c.map((v) => v - off);
  const peak = Math.max(...r);
  const start = 0.76;
  if (peak < start) return r;
  const d = 1 - start;
  const np = 1 - (d * d) / (peak + d - start);
  const g = 1 - 1 / (0.15 * (peak - np) + 1);
  return r.map((v) => { const s = v * (np / peak); return s + (np - s) * g; });
}

/** The colour to paint so that, after Neutral tone mapping, the screen shows `target` (the light page background). */
function preTone(target: THREE.Color): THREE.Color {
  const t = [target.r, target.g, target.b];
  let x = [...t];
  for (let i = 0; i < 24; i++) { const y = neutralTone(x); x = x.map((v, k) => Math.max(0, v + t[k] - y[k])); }
  return new THREE.Color().setRGB(x[0], x[1], x[2]);
}

/** Everything the theme changes. Lerped by a single 0 (dark) .. 1 (light) mix, so a theme switch never rebuilds. */
type Look = {
  bg: THREE.Color; epoxy: THREE.Color; epoxyOpacity: number; env: number;
  hemiSky: THREE.Color; hemiGround: THREE.Color; hemi: number; strip: number; key: number;
  bloom: number; line: THREE.Color; grid: THREE.Color;
};
const col = (h: string) => new THREE.Color(h);
const DARK: Look = {
      bg: col("#0b0d0f"), epoxy: col("#24282b"), epoxyOpacity: 0.66, env: 0.22,
  hemiSky: col("#727a80"), hemiGround: col("#1b1c1c"), hemi: 0.95, strip: 2.0, key: 0.9,
  bloom: 0.08, line: col("#bfe0ff"), grid: col("#5d8fc4"),
};
const LIGHT: Look = {
  bg: preTone(col("#e9e6df")), epoxy: col("#c4bfb4"), epoxyOpacity: 0.7, env: 0.4,
  hemiSky: col("#ffffff"), hemiGround: col("#d8d3c8"), hemi: 0.9, strip: 2.0, key: 0.8,
  bloom: 0.08, line: col("#1f2a33"), grid: col("#1f2a33"),
};

function disposeObject(root: THREE.Object3D) {
  root.traverse((o) => {
    const m = o as THREE.Mesh;
    m.geometry?.dispose();
    const mats = Array.isArray(m.material) ? m.material : m.material ? [m.material] : [];
    for (const mat of mats) {
      for (const v of Object.values(mat)) if (v instanceof THREE.Texture) v.dispose();
      mat.dispose();
    }
  });
}

export default function LineStage(props: LineStageProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const live = useRef(props);
  live.current = props;

  useEffect(() => {
    const el = host.current!;
    let disposed = false;
    let failed = false;
    let raf = 0;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    } catch (e) {
      console.warn("LineStage: WebGL unavailable", e);
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
    renderer.toneMapping = THREE.AgXToneMapping;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    const canvas = renderer.domElement;
    canvas.style.cssText = "display:block;width:100%;height:100%";
    el.appendChild(canvas);

    const scene = new THREE.Scene();
    const bgColor = DARK.bg.clone();
    scene.background = bgColor;
    scene.fog = new THREE.Fog(DARK.bg.clone(), 95, 170);
    const pmrem = new THREE.PMREMGenerator(renderer);
    const roomEnv = new RoomEnvironment();
    scene.environment = pmrem.fromScene(roomEnv, 0.04).texture;
    scene.environmentIntensity = DARK.env;

    const camera = new THREE.PerspectiveCamera(40, 16 / 9, 0.3, 400);
    camera.position.set(19, 10, 28);

    // Simple neutral factory light; colored illumination is reserved for status lamps.
    RectAreaLightUniformsLib.init();
    const strips = [4.5, -4.5].map((y) => {
      const strip = new THREE.RectAreaLight("#f4f1eb", DARK.strip, 76, 3.0);
      strip.position.set(10, 9, -y);
      strip.lookAt(10, 0, -y);
      scene.add(strip);
      return strip;
    });
    const key = new THREE.DirectionalLight("#f1eee8", DARK.key);
    key.position.set(-20, 30, 25);
    const hemi = new THREE.HemisphereLight(DARK.hemiSky.clone(), DARK.hemiGround.clone(), DARK.hemi);
    scene.add(key, hemi);
    const surround = new THREE.RectAreaLight("#c3d4e2", 0.9, 72, 7);
    surround.position.set(10, 9, -18);
    surround.lookAt(10, 0, 0);
    scene.add(surround);

    // Sealed-concrete tiles over a restrained floor reflection.
    const mirror = new Reflector(new THREE.PlaneGeometry(96, 40), {
      textureWidth: 1024, textureHeight: 512, color: new THREE.Color("#7b848e"), clipBias: 0.003,
    });
    mirror.rotation.x = -Math.PI / 2;
    mirror.position.set(10, -0.006, 0);
    mirror.renderOrder = -1;
    scene.add(mirror);
    const tiles = floorTexture(renderer.capabilities.getMaxAnisotropy());
    tiles.repeat.set(96 / 2, 40 / 2); // 2 m tiles
    const epoxyMat = new THREE.MeshStandardMaterial({
      map: tiles, color: DARK.epoxy.clone(), roughness: 0.54, metalness: 0.03, transparent: true,
      opacity: DARK.epoxyOpacity, depthWrite: false, envMapIntensity: 0.1,
    });
    const epoxy = new THREE.Mesh(new THREE.PlaneGeometry(96, 40), epoxyMat);
    epoxy.rotation.x = -Math.PI / 2;
    epoxy.position.set(10, 0.002, 0);
    scene.add(epoxy);
    const grid = new THREE.GridHelper(120, 60, 0xffffff, 0xffffff);
    const gridMat = grid.material as THREE.LineBasicMaterial;
    gridMat.transparent = true; gridMat.depthWrite = false; gridMat.opacity = 0.1;
    grid.position.set(10, 0.006, 0);
    scene.add(grid);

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
    const bloom = new UnrealBloomPass(new THREE.Vector2(1024, 576), DARK.bloom, 0.3, 1.2);
    composer.addPass(bloom);
    composer.addPass(new OutputPass());

    // ---------------------------------------------------------------- animation state
    /** Damped values the frame is drawn from, and the targets the scroll story asks for. */
    const cur = { pos: new THREE.Vector3(19, 10, 28), look: new THREE.Vector3(11, 0, -2), fov: 40, frame: 1, bp: 1 };
    const tgt = { pos: new THREE.Vector3(19, 10, 28), look: new THREE.Vector3(11, 0, -2), fov: 40, frame: 1, bp: 1 };
    let mix = live.current.theme === "light" ? 1 : 0;
    const state = { progress: 0, beat: "hero", frame: 1, blueprint: 1, mix, ready: false, fps: 0 };

    const poses = new Map<string, Pose>();
    const defaultPose = (): Pose => ({ pos: new THREE.Vector3(18.7, 10.5, 28.1), target: new THREE.Vector3(11, 0, -2), lens: 24 });
    const poseOf = (name: string) => poses.get(name) ?? poses.get("Wide") ?? poses.values().next().value ?? defaultPose();
    const poseA: Pose = defaultPose(), poseB: Pose = defaultPose();
    const offset = new THREE.Vector3();
    /** out = pose swung `deg` degrees around world Y through its own target. */
    const yawed = (out: Pose, base: Pose, deg: number) => {
      offset.subVectors(base.pos, base.target).applyAxisAngle(THREE.Object3D.DEFAULT_UP, (deg * Math.PI) / 180);
      out.pos.copy(base.target).add(offset);
      out.target.copy(base.target);
      out.lens = base.lens;
      return out;
    };
    const computeTargets = (progress: number, aspect: number) => {
      const { beat, index, local } = beatAt(progress);
      tgt.frame = lerp(beat.film[0], beat.film[1], local);
      tgt.bp = lerp(beat.blueprint[0], beat.blueprint[1], smoothstep(local));
      const prev = BEATS[Math.max(0, index - 1)];
      const a = yawed(poseA, poseOf(prev.shot), index > 0 ? prev.orbit : 0);
      const b = yawed(poseB, poseOf(beat.shot), beat.orbit * local);
      const w = index === 0 ? 1 : easeInOut(clamp01(local / BLEND));
      tgt.pos.lerpVectors(a.pos, b.pos, w);
      tgt.look.lerpVectors(a.target, b.target, w);
      const lens = lerp(a.lens, b.lens, w);
      // Blender's sensor is 36 mm wide: the shot's horizontal field is fixed; narrow panels widen the lens and pull back
      let tanHalf = 18 / lens / Math.max(aspect, 1);
      if (aspect < 1.2) {
        const s = 1.2 / aspect;
        const widen = Math.min(s, 1.5);
        tanHalf *= widen;
        if (s > widen) tgt.pos.sub(tgt.look).multiplyScalar(s / widen).add(tgt.look);
      }
      tgt.fov = Math.min(105, 2 * Math.atan(tanHalf) * (180 / Math.PI));
      state.beat = beat.id;
    };

    // ---------------------------------------------------------------- theme + blueprint appearance
    const lineMat = new THREE.LineBasicMaterial({ color: DARK.line.clone(), transparent: true, opacity: 0, depthWrite: false });
    lineMat.visible = false;
    let lookDirty = true;
    const applyLook = (m: number, b: number) => {
      const lerpC = (out: THREE.Color, a: THREE.Color, c: THREE.Color) => out.lerpColors(a, c, m);
      // the light page background is matched through Neutral tone mapping (AgX would dim and tint it)
      bgColor.lerpColors(DARK.bg, LIGHT.bg, m);
      (scene.fog as THREE.Fog).color.copy(bgColor);
      const tm = m > 0.5 ? THREE.NeutralToneMapping : THREE.AgXToneMapping;
      if (renderer.toneMapping !== tm) renderer.toneMapping = tm;
      scene.environmentIntensity = lerp(DARK.env, LIGHT.env, m);
      hemi.color.lerpColors(DARK.hemiSky, LIGHT.hemiSky, m);
      hemi.groundColor.lerpColors(DARK.hemiGround, LIGHT.hemiGround, m);
      hemi.intensity = lerp(DARK.hemi, LIGHT.hemi, m);
      for (const s of strips) s.intensity = lerp(DARK.strip, LIGHT.strip, m);
      key.intensity = lerp(DARK.key, LIGHT.key, m);
      bloom.strength = lerp(DARK.bloom, LIGHT.bloom, m) * (1 - 0.8 * b);
      // Floor fades out as the line turns to line-art.
      lerpC(epoxyMat.color, DARK.epoxy, LIGHT.epoxy);
      mirror.visible = epoxy.visible = b <= 0.99;
      epoxyMat.opacity = lerp(DARK.epoxyOpacity, LIGHT.epoxyOpacity, m) * (1 - b);
      // blueprint lines and ground grid
      lerpC(lineMat.color, DARK.line, LIGHT.line);
      lineMat.opacity = b * 0.9;
      lineMat.visible = b > 0.005;
      lerpC(gridMat.color, DARK.grid, LIGHT.grid);
      gridMat.opacity = lerp(0.025, 0.28, b) * lerp(1, 0.6, m);
    };

    // ---------------------------------------------------------------- the model, filled once it is in
    type MatRec = {
      mat: THREE.Material; mesh: THREE.Mesh; baseOpacity: number; baseTransparent: boolean; baseDepthWrite: boolean;
      keys?: Keys; mode: 0 | 1 | 2;
    };
    type FxRig = { mat: THREE.MeshStandardMaterial; fx: MatFx };
    type BeltRig = { tex: THREE.Texture; keys: Keys | undefined };
    type LightRig = { light: THREE.PointLight | THREE.SpotLight; keys: Keys; scale: number };
    let mixer: THREE.AnimationMixer | null = null;
    let root: THREE.Object3D | null = null;
    let modelReady = false;
    const recs: MatRec[] = [];
    const fxRigs: FxRig[] = [];
    const beltRigs: BeltRig[] = [];
    const lightRigs: LightRig[] = [];
    const lineGeoms = new Map<string, THREE.EdgesGeometry>();
    const warmGroup = new THREE.Group();
    const warmMats: THREE.Material[] = [];
    let fps = 24;
    let stageDirty = true;
    let readyFired = false;

    const applyFilm = (f: number) => {
      mixer?.setTime(f / fps);
      for (const { mat, fx } of fxRigs) {
        const e = sample(fx.emissiveIntensity, f);
        if (e !== null) mat.emissiveIntensity = e * EMIT;
        if (fx.emissive) {
          mat.emissive.setRGB(
            sample(fx.emissive[0], f) ?? fx.static?.emissive[0] ?? 0, sample(fx.emissive[1], f) ?? fx.static?.emissive[1] ?? 0,
            sample(fx.emissive[2], f) ?? fx.static?.emissive[2] ?? 0, THREE.LinearSRGBColorSpace);
        }
        if (fx.color) {
          mat.color.setRGB(
            sample(fx.color[0], f) ?? fx.static?.color[0] ?? 0, sample(fx.color[1], f) ?? fx.static?.color[1] ?? 0,
            sample(fx.color[2], f) ?? fx.static?.color[2] ?? 0, THREE.LinearSRGBColorSpace);
        }
      }
      for (const b of beltRigs) { const v = sample(b.keys, f); if (v !== null) b.tex.offset.x = v / BELT_PERIOD; }
      for (const l of lightRigs) l.light.intensity = (sample(l.keys, f) ?? 0) * l.scale;
    };
    /** Solid materials fade out (and are skipped entirely once invisible) as the blueprint takes over. */
    const applySolids = (f: number, b: number) => {
      const mode = b < 0.01 ? 0 : b > 0.99 ? 2 : 1;
      for (const r of recs) {
        const base = r.keys ? sample(r.keys, f) ?? r.baseOpacity : r.baseOpacity;
        if (mode !== r.mode) {
          r.mode = mode;
          const wasT = r.mat.transparent;
          r.mat.visible = mode !== 2;
          r.mat.transparent = mode === 1 ? true : r.baseTransparent;
          r.mat.depthWrite = mode === 1 ? false : r.baseDepthWrite;
          if (wasT !== r.mat.transparent) r.mat.needsUpdate = true;
        }
        if (mode === 0) r.mat.opacity = base;
        else if (mode === 1) r.mat.opacity = base * (1 - b);
      }
    };

    Promise.all([
      fetch(FX).then((r) => { if (!r.ok) throw new Error(`fx ${r.status}`); return r.json() as Promise<Fx>; }),
      new GLTFLoader().loadAsync(GLB, (e) => {
        if (e.total > 0) live.current.onLoadProgress?.(Math.min(99, Math.round((e.loaded / e.total) * 100)));
      }),
    ]).then(async ([fx, gltf]) => {
      if (disposed) return;
      live.current.onLoadProgress?.(100);
      fps = fx.fps || 24;
      for (const s of fx.shots) {
        poses.set(s.name, { pos: b2t(s.position), target: b2t(s.target ?? [11, 2, 0]), lens: s.lens });
      }
      root = gltf.scene;
      const stripe = beltTexture();
      const beltByMat = new Map(Object.entries(fx.belt_objects).map(([obj, b]) => [b.material, { ...b, obj }]));

      // material prep, as line-model.tsx: non-fx emission scaled, anisotropy off, floor slab hidden, belt UVs rebuilt
      root.traverse((o) => {
        const mesh = o as THREE.Mesh;
        if (!mesh.isMesh) return;
        const list = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        list.forEach((raw) => {
          const mat = raw as THREE.MeshStandardMaterial;
          if (mat.userData.prepared) return;
          mat.userData.prepared = true;
          const f = fx.materials[mat.name];
          if (mat.emissiveIntensity !== undefined && !f?.emissiveIntensity) mat.emissiveIntensity *= EMIT;
          const phys = mat as THREE.MeshPhysicalMaterial;
          if (phys.isMeshPhysicalMaterial && phys.anisotropy) phys.anisotropy = 0;
          if (f) {
            if (f.static && f.emissiveIntensity) mat.emissive.setRGB(f.static.emissive[0], f.static.emissive[1], f.static.emissive[2], THREE.LinearSRGBColorSpace);
            if (f.opacity) { mat.alphaTest = 0; mat.transparent = true; mat.depthWrite = false; }
            fxRigs.push({ mat, fx: f });
          }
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
          tex.repeat.set(1 / BELT_PERIOD, 1);
          list.forEach((m) => m.dispose());
          mesh.material = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.5, metalness: 0.1 });
          beltRigs.push({ tex, keys: fx.belts[belt.material]?.[belt.axis === "x" ? "0" : "1"] });
        }
      });

      // blueprint: every mesh gets its hard edges as a child line set (one shared material, geometry shared per mesh geometry)
      const meshes: THREE.Mesh[] = [];
      root.traverse((o) => { if ((o as THREE.Mesh).isMesh) meshes.push(o as THREE.Mesh); });
      const seen = new Set<THREE.Material>();
      for (const mesh of meshes) {
        const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        for (const mat of mats) {
          if (seen.has(mat)) continue;
          seen.add(mat);
          recs.push({
            mat, mesh, baseOpacity: mat.opacity, baseTransparent: mat.transparent, baseDepthWrite: mat.depthWrite,
            keys: fx.materials[mat.name]?.opacity, mode: 0,
          });
        }
        if (mesh.name === "SM_FloorSlab" || /^SM_Smoke_/.test(mesh.name) || !mesh.geometry.attributes.position) continue;
        let edges = lineGeoms.get(mesh.geometry.uuid);
        if (!edges) { edges = new THREE.EdgesGeometry(mesh.geometry, 28); lineGeoms.set(mesh.geometry.uuid, edges); }
        if (!edges.attributes.position?.count) continue;
        const lines = new THREE.LineSegments(edges, lineMat);
        lines.name = `${mesh.name}_edges`;
        mesh.add(lines);
      }

      // the film's own fault lights, parked dark until the film frame lights them
      for (const l of fx.lights) {
        const color = new THREE.Color().setRGB(l.color[0], l.color[1], l.color[2], THREE.LinearSRGBColorSpace);
        if (l.type === "SPOT") {
          const spot = new THREE.SpotLight(color, 0, 25, (l.angle ?? 1) / 2, 0.6, 1.5);
          spot.position.copy(b2t(l.position));
          spot.target.position.copy(spot.position).add(b2t(l.direction));
          scene.add(spot, spot.target);
          lightRigs.push({ light: spot, keys: l.energy, scale: 0.012 });
        } else {
          const point = new THREE.PointLight(color, 0, 18, 1.5);
          point.position.copy(b2t(l.position));
          scene.add(point);
          lightRigs.push({ light: point, keys: l.energy, scale: 0.025 });
        }
      }

      // the film: one LoopOnce clip per animated object, scrubbed with setTime
      mixer = new THREE.AnimationMixer(root);
      for (const clip of gltf.animations) {
        const action = mixer.clipAction(clip);
        action.setLoop(THREE.LoopOnce, 1);
        action.clampWhenFinished = true;
        action.play();
      }

      // Warm the shader programs of both material states (opaque, and fading) off-screen so the first scroll through
      // the blueprint does not stall; the warm clones keep both programs alive for the stage's lifetime.
      try {
        for (const r of recs) {
          const states: [boolean, boolean][] = [[r.baseTransparent, r.baseDepthWrite]];
          if (!r.baseTransparent) states.push([true, false]);
          for (const [transparent, depthWrite] of states) {
            const clone = r.mat.clone();
            clone.transparent = transparent; clone.depthWrite = depthWrite; clone.visible = true;
            warmMats.push(clone);
            warmGroup.add(new THREE.Mesh(r.mesh.geometry, clone));
          }
        }
        lineMat.visible = true;
        await Promise.race([
          renderer.compileAsync(warmGroup, camera, scene),
          new Promise((resolve) => setTimeout(resolve, 6000)),
        ]);
      } catch (e) {
        console.warn("LineStage: shader warm-up skipped", e);
      }
      if (disposed) return;

      scene.add(root);
      modelReady = true;
      stageDirty = true;
      snapNext = true;
      wake();
    }).catch((e) => {
      if (disposed || failed) return;
      failed = true;
      canvas.style.display = "none";
      console.warn("LineStage: could not load the model", e);
    });

    // ---------------------------------------------------------------- size, visibility
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      composer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      stageDirty = true;
      wake();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    let onScreen = true;
    const io = typeof IntersectionObserver !== "undefined"
      ? new IntersectionObserver((entries) => { onScreen = entries[entries.length - 1]?.isIntersecting ?? true; wake(); })
      : null;
    io?.observe(el);
    const onVisibility = () => wake();
    document.addEventListener("visibilitychange", onVisibility);
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

    // ---------------------------------------------------------------- loop
    let lastMs = 0;
    let tAnim = 0;
    let snapNext = true;
    const breath = new THREE.Vector3();
    const shouldRun = () => !disposed && !failed && onScreen && !document.hidden;
    function wake() {
      if (raf || !shouldRun()) return;
      lastMs = performance.now();
      raf = requestAnimationFrame(step);
    }
    function step(nowMs: number) {
      raf = 0;
      if (!shouldRun()) return;
      raf = requestAnimationFrame(step);
      const dt = Math.min(0.1, Math.max(0, (nowMs - lastMs) / 1000));
      lastMs = nowMs;
      tAnim += dt;
      const reduced = reduce.matches;
      const snap = snapNext || reduced;
      snapNext = false;

      const { progress, theme } = live.current;
      computeTargets(Number.isFinite(progress) ? clamp01(progress) : 0, camera.aspect);
      const kc = snap ? 1 : 1 - Math.exp(-dt / TAU_CAM);
      const kf = snap ? 1 : 1 - Math.exp(-dt / TAU_FRAME);
      cur.pos.lerp(tgt.pos, kc);
      cur.look.lerp(tgt.look, kc);
      cur.fov = lerp(cur.fov, tgt.fov, kc);
      const prevFrame = cur.frame, prevBp = cur.bp;
      cur.frame = Math.abs(tgt.frame - cur.frame) < 0.005 ? tgt.frame : lerp(cur.frame, tgt.frame, kf);
      cur.bp = Math.abs(tgt.bp - cur.bp) < 0.0005 ? tgt.bp : lerp(cur.bp, tgt.bp, kc);

      const wantMix = theme === "light" ? 1 : 0;
      const prevMix = mix;
      mix = snap || Math.abs(wantMix - mix) < 0.002 ? wantMix : lerp(mix, wantMix, 1 - Math.exp(-dt / TAU_THEME));

      // camera, with a little idle breathing so the hero never looks frozen
      const dist = cur.pos.distanceTo(cur.look);
      if (reduced) breath.set(0, 0, 0);
      else breath.set(Math.sin(tAnim * 0.41), Math.sin(tAnim * 0.33 + 1.3) * 0.7, Math.sin(tAnim * 0.27 + 2.1)).multiplyScalar(0.003 * dist);
      camera.position.copy(cur.pos).add(breath);
      camera.lookAt(offset.copy(cur.look).addScaledVector(breath, -0.5));
      if (Math.abs(camera.fov - cur.fov) > 1e-3) { camera.fov = cur.fov; camera.updateProjectionMatrix(); }

      if (modelReady) {
        const filmMoved = stageDirty || Math.abs(cur.frame - prevFrame) > 1e-6;
        const bpMoved = stageDirty || Math.abs(cur.bp - prevBp) > 1e-6;
        if (filmMoved) applyFilm(cur.frame);
        if (filmMoved || bpMoved) applySolids(cur.frame, cur.bp);
      }
      if (lookDirty || stageDirty || mix !== prevMix || cur.bp !== prevBp) {
        applyLook(mix, cur.bp);
        lookDirty = false;
      }
      stageDirty = false;
      state.progress = progress; state.frame = cur.frame; state.blueprint = cur.bp; state.mix = mix;

      composer.render();
      if (modelReady && !readyFired) {
        readyFired = true;
        state.ready = true;
        live.current.onReady?.();
      }
    }
    resize();
    wake();
    if (process.env.NODE_ENV !== "production") (window as unknown as Record<string, unknown>).__lineStage = { scene, camera, renderer, state };

    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      raf = 0;
      ro.disconnect();
      io?.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      mixer?.stopAllAction();
      if (root) mixer?.uncacheRoot(root);
      if (root) disposeObject(root);
      warmMats.forEach((m) => m.dispose());
      lineGeoms.forEach((g) => g.dispose());
      lineMat.dispose();
      disposeObject(scene);
      mirror.dispose();
      grid.geometry.dispose();
      gridMat.dispose();
      tiles.dispose();
      scene.environment?.dispose();
      roomEnv.dispose();
      bloom.dispose();
      composer.dispose();
      pmrem.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
      if (process.env.NODE_ENV !== "production") delete (window as unknown as Record<string, unknown>).__lineStage;
    };
  }, []);

  return <div className="line-stage" ref={host} style={{ position: "absolute", inset: 0, overflow: "hidden" }} />;
}

/**
 * The landing page's pinned 3D story: one scroll range drives both the 3D stage (line-stage.tsx) and the text
 * overlays (the landing page). `progress` runs 0..1 over the pinned section; each beat owns a slice of it.
 *
 * - `shot`: the camera shot of factorysim-fx.json (`shots[].name`) the camera settles on during the beat.
 * - `film`: Blender frames [from, to] the line's recorded scenario plays across the beat (24 fps, 1..1800):
 *   normal running, M2 heats up (215), trips offline (300), batches pile up, LINE-A reroutes over C-X12 (760),
 *   throughput recovers. Scroll scrubs it forwards and backwards.
 * - `blueprint`: 1 = the line drawn as line-art (edges only), 0 = fully rendered materials, eased across the beat.
 * - `orbit`: degrees the camera swings around its target across the beat (a slow turn, Atlas-style).
 */
export type Beat = {
  id: "hero" | "problem" | "pileup" | "forge" | "recover" | "proof";
  from: number; to: number;
  shot: string;
  film: [number, number];
  blueprint: [number, number];
  orbit: number;
};

export const BEATS: Beat[] = [
  { id: "hero", from: 0, to: 0.14, shot: "Wide", film: [1, 1], blueprint: [1, 1], orbit: 18 },
  { id: "problem", from: 0.14, to: 0.32, shot: "M2 overheats", film: [1, 300], blueprint: [1, 0], orbit: 10 },
  { id: "pileup", from: 0.32, to: 0.48, shot: "Pile-up", film: [300, 700], blueprint: [0, 0], orbit: 8 },
  { id: "forge", from: 0.48, to: 0.7, shot: "Overview", film: [700, 760], blueprint: [0, 0.65], orbit: 24 },
  { id: "recover", from: 0.7, to: 0.88, shot: "Reroute", film: [760, 1250], blueprint: [0.65, 0], orbit: 10 },
  { id: "proof", from: 0.88, to: 1, shot: "Finished goods", film: [1250, 1800], blueprint: [0, 0], orbit: 6 },
];

/** The beat at a progress value and how far through it we are (0..1). */
export function beatAt(progress: number): { beat: Beat; index: number; local: number } {
  const p = Math.max(0, Math.min(1, progress));
  const index = Math.max(0, BEATS.findIndex((b) => p >= b.from && p <= b.to));
  const beat = BEATS[index];
  return { beat, index, local: beat.to > beat.from ? (p - beat.from) / (beat.to - beat.from) : 0 };
}

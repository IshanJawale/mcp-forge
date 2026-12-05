// FORGE poster results. Fill these in from the experiment grid (PLAN §13) before printing,
// then run render.ps1. A value left as null prints as a dash, and render.ps1 warns about it.
// Never type a number here that did not come from the verifier and the event log.
window.FORGE_RESULTS = {
  grid: { tasks: 46, configs: 8, trials: 3 },

  // The two builder sizes the grid compares (configs ending -S and -L). Change these once the
  // final pair is chosen; every model name on the poster comes from here.
  models: {
    small: { name: "Qwen3.5 0.8B", short: "0.8B" },
    large: { name: "Qwen3.5 9B", short: "9B" },
    // Measured serving speed of the small builder (python -m experiments.bench_serving).
    // Re-measure if the small model changes.
    speed: { label: "0.8B on a laptop", tokPerSec: 263, note: "3.1 GB of VRAM with the 1B decider" },
  },

  // Success rate in percent (verifier PASS, mean over trials), one value per config.
  success: {
    "N-S": null, "N-L": null,
    "F-S": null, "F-L": null,
    "FS-S": null, "FS-L": null,
    "FSD-S": null, "FSD-L": null,
  },

  // RQ2 (0.8B + FORGE vs a bare 9B) is computed from `success`: FSD-S minus N-L.
  // RQ5: percent of tools broken by the API v2 switch that the agent repaired.
  selfHeal: null,
  // RQ3: wall-time speed-up of FS over F (for example 1.8 means 1.8x faster).
  subagentSpeedup: null,
  // RQ4: success-rate gain of FSD over FS, in percentage points (0.8B builder).
  deciderGain: null,
};

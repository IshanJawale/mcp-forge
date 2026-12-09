// node scripts/run.mjs <mission|plant> <dev|build|start> [next args...]
// Sets FORGE_SURFACE so the two surfaces use separate build directories and can run side by side.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";

const [surface, command, ...rest] = process.argv.slice(2);
if (!["mission", "plant"].includes(surface) || !["dev", "build", "start"].includes(command)) {
  console.error("usage: run.mjs <mission|plant> <dev|build|start> [next args]");
  process.exit(2);
}
const next = createRequire(import.meta.url).resolve("next/dist/bin/next");
const args = [next, command, ...(command === "build" ? ["--webpack"] : []), ...rest];
const child = spawn(process.execPath, args, { stdio: "inherit", env: { ...process.env, FORGE_SURFACE: surface } });
child.on("exit", (code) => process.exit(code ?? 1));

import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const control = new URL(process.env.FORGE_CONTROL_URL || "http://127.0.0.1:8765");
if (!["127.0.0.1", "localhost", "[::1]"].includes(control.hostname) ||
    control.protocol !== "http:" || control.username || control.password ||
    control.pathname !== "/" || control.search || control.hash) {
  throw new Error("FORGE_CONTROL_URL must be a loopback HTTP origin");
}

// Two surfaces share this code base and run as two independent servers (see scripts/run.mjs):
//   mission (default, :3100): FORGE Mission Control, the AI side
//   plant   (:3200): FactorySim plant operations, the application side; "/" serves /plant
const plant = process.env.FORGE_SURFACE === "plant";
// Mission Control never draws the plant: its plant routes send the browser to the plant's own app.
const plantApp = process.env.FORGE_PLANT_URL || "http://localhost:3200";

export default {
  outputFileTracingRoot: root,
  turbopack: { root },
  compress: false, // gzip would buffer the SSE streams that pass through the /control proxy
  distDir: plant ? ".next-plant" : ".next",
  async redirects() {
    return plant ? [] : ["/plant", "/factory"].map((source) => ({ source, destination: `${plantApp}/`, permanent: false }));
  },
  async rewrites() {
    return {
      beforeFiles: plant ? [{ source: "/", destination: "/plant" }] : [],
      afterFiles: [{ source: "/control/:path*", destination: `${control.origin}/:path*` }],
    };
  },
};

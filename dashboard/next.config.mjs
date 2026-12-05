import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const control = new URL(process.env.FORGE_CONTROL_URL || "http://127.0.0.1:8765");
if (!["127.0.0.1", "localhost", "[::1]"].includes(control.hostname) ||
    control.protocol !== "http:" || control.username || control.password ||
    control.pathname !== "/" || control.search || control.hash) {
  throw new Error("FORGE_CONTROL_URL must be a loopback HTTP origin");
}

export default {
  outputFileTracingRoot: root,
  turbopack: { root },
  async rewrites() {
    return [{ source: "/control/:path*", destination: `${control.origin}/:path*` }];
  },
};

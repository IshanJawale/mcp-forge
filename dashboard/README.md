# FORGE dashboard

The operator dashboard launches ShopSim and its agent environment, streams the run trace,
and shows the verifier verdict and tested tool revisions after the run. Past sessions replay
through the same event reducer.

Start the loopback Control API from the repository root:

```sh
uv run python -m experiments.control
```

Use `uv run python -m experiments.control --replay-demo --data-dir data/control-demo` for a
recorded ShopSim run and fake environments. The operator API listens on port 8765 by default.

```sh
cd dashboard
npm ci
npm test
npm run dev -- --hostname 127.0.0.1
```

The Next.js server proxies `/control` to the loopback API. Set `FORGE_CONTROL_URL` before
starting or building Next.js if using a different loopback origin.

The `/factory` route keeps the M4 recovery preview from the FactorySim proposal. Its four
fixture snapshots cover the baseline, failure, staging, and applied schedule. A live feed
needs FactorySim simulator snapshots and projector output.

[FactorySim proposal](https://github.com/IshanJawale/mcp-forge/blob/b088565/alternative.md)

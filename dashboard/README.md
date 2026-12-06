# FORGE dashboard

The FactorySim view is a Next.js preview of the proposed M4 recovery demo. It replays four
hand-authored fixtures covering the baseline, machine failure, staging repair, and applied
schedule. The floor and schedule show the selected snapshot. Energy and completion times
are labelled as projections. The preview contains no verifier data.

```sh
cd dashboard
npm ci
npm test
npm run dev
```

Open the local Next.js URL and use the replay controls or select a snapshot. The eventual
Control API can provide the same view model from simulator snapshots and projector output.
The type in `app/factory-data.ts` is a UI fixture shape. The simulator and its API schema
are tracked separately.

[FactorySim proposal](https://github.com/IshanJawale/mcp-forge/blob/b088565/alternative.md)

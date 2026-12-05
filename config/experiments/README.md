# config/experiments

Shared (either may change; tell the other person).

- `configs.yaml`: N-S ... FSD-L harness configs (PLAN §18.1); `size` decides scheduling.
- `<grid>.yaml` (`smoke`, `headline`): configs x objectives x trials, seed, budgets, `parallel_small`.

Run with `uv run python -m experiments.run --grid <name> [--size small|large]`. A batch runs one size, because only one builder model is loaded on the GPU at a time. models.yaml and harness.yaml live in `config/`.

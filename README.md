# AgentOS

Small local models that learn unseen applications from their documentation and build their own MCP tools.

The end result is a web frontend: **Launch App** starts the test application in an isolated Docker
environment, **Launch Agent** starts our agent and harness in a second isolated environment, then you
give it an objective and watch it research, build, test and repair its own MCP tool live, followed by
the hidden verifier's verdict and the experiment results (PLAN.md §17).

- [PLAN.md](PLAN.md): architecture, experiments, roadmap
- [AGENT.md](AGENT.md): runtime agent specifications
- [CLAUDE.md](CLAUDE.md): contributor / coding-assistant guide
- [TEAM.md](TEAM.md): who builds what (Ishan / Soham), milestones, working rules
- [simapp/README.md](simapp/README.md): ShopSim, the simulated application the agents work on

## Local model smoke test

Download the [Qwen 0.8B Q8_0 checkpoint](https://huggingface.co/ggml-org/Qwen3.5-0.8B-GGUF/blob/1c0b529/Qwen3.5-0.8B-Q8_0.gguf)
as `data/models/builder-small.gguf`. Compare its SHA-256 to
`config/models.yaml` before starting the server.

```sh
uv sync --locked
docker compose up -d llm-builder
curl --fail http://127.0.0.1:8080/health
AGENTOS_RUN_LLM=1 uv run pytest -m llm
```

Run the test once the health endpoint returns HTTP 200. It requests a grammar-constrained
RESEARCH action and validates the response against the same Pydantic schema. The standard
test suite uses scripted or mocked responses and needs no model.

To start the separate decision server, place the
[Llama 3.2 1B Q8_0 checkpoint](https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/blob/2f11551/Llama-3.2-1B-Instruct-Q8_0.gguf)
at `data/models/decider.gguf`, check its SHA-256, and run `docker compose up -d llm-decider`.

## Run the first read-only objective

With `llm-builder` healthy, start ShopSim in another terminal with `uv run simapp serve`.
From the repository root, run:

```sh
uv run python -m agentos run --objective shopsim-platinum-maharashtra
```

This reads the public ShopSim documentation through the hybrid index, probes the public API
with GET requests, and checks the result before submitting an integer answer. The CLI prints
the submission and the path to its JSONL trace under `data/runs/`. The optional
`AGENTOS_RUN_LLM=1 uv run pytest -m llm` suite grades the answer against a fresh seed-42
ShopSim instance, including a check for side effects.

## Exercise the write workflow

Run `uv run pytest tests/agentos/test_write.py -m 'not llm'` to exercise `WriteHarness` against
the shared Workbench contract. The tests use scripted model replies and `FakeWorkbench`. They
cover a staging failure, a versioned repair with the frozen suite, registration, a simulated
live call, and a public GET self-check. For an action objective such as
`shopsim-delay-compensation`, the isolated harness CLI uses the session's remote broker and
writes a SQLite revision registry beside the JSONL trace in the run directory.

Pass `--subagents` to enable the scoped researcher, builder, test writer, and debugger workers.
Pass `--harness naive` for the free-text baseline or `--decision-model decider` for a local write controller.

The [operator dashboard](dashboard/README.md) can launch environments, stream and replay runs,
and inspect the verifier results and tool revisions. Start its backend with `uv run python -m experiments.control`.

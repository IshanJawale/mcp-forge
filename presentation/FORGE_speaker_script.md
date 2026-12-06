# FORGE: final presentation script

5 slides, about **4:45 of speaking** before the demo video (1:55). The same text is in each slide's speaker notes in `FORGE_final.pptx`.

| # | Slide | Speaker | Time | Clicks |
|---|---|---|---|---|
| 1 | Research Motivation | Soham | ~65 s | poll → tiles + research question |
| 2 | System Architecture | Soham | ~80 s | diagram builds itself (environments → components → connections) → workflow |
| 3 | FactorySim: One Example App | Ishan | ~55 s | none (builds itself) |
| 4 | FORGE at a Glance | Ishan | ~60 s | none (builds itself) |
| 5 | Let's Put FORGE to the Test | Soham | ~25 s | bet + watch list → video plays |

`[CLICK]` marks a click. Slides 2–5 open with a Morph transition, and content that builds by itself starts as soon as the slide appears.

---

## 1 · Research Motivation · Soham · ~65 s

Quick show of hands. **[CLICK: poll]** Would you let an AI build the software that runs your factory, tonight, on a laptop? Keep that answer in mind; we'll come back to it.

Here's the situation. A reflow oven on an electronics line overheats and trips offline. The fix is written down in the plant's manual. But no AI agent can act on it, because agents only work through tools someone has already built: what the industry calls MCP servers, short for Model Context Protocol.

**[CLICK: tiles]** Most software has no such tools. Plants, hospitals and labs run custom systems. They can't wait months for an integration, and they often can't send their data to a cloud model.

So our bet: a small model, 4 billion parameters, on one laptop GPU, that reads the documentation and builds the missing tool itself. Our research question: how much of the gap between a tiny and a large model can good engineering around the model close? That engineering is FORGE.

## 2 · System Architecture · Soham · ~80 s

Every FORGE run happens in three sealed environments.

Top left, the agent. A lead agent, running in a harness we wrote from scratch, starts helper agents of its own: four researchers, a builder, a test writer and a debugger. A tiny decision model, a one-billion-parameter LLM (large language model), picks each next move. The agent looks things up in the app's docs with retrieval-augmented generation, RAG for short.

Top right, the application, cut off from the internet: the live plant, a disposable staging copy, and a sandbox for the tool FORGE writes. The agent never gets the keys. It can only send read-only probes to the public API, and later call its own tool.

Underneath, the control plane on the host. It spawns fresh environments for every run, serves the local models, starts the sandbox, and holds a hidden verifier that grades the plant with plain code, no AI involved.

**[CLICK: workflow]** Follow the numbers.
1. Research: read the docs and probe the API.
2. Freeze a spec together with its tests.
3. Write the code slot by slot.
4. Test it on staging.
5. If a test fails, repair only the broken part. The tests are locked, so it can't cheat its way to green.
6. Register the tool.
7. Run it once on live.
8. The hidden verifier decides.

> **Handoff:** "Ishan will show you the world we test it in."

## 3 · FactorySim: One Example App · Ishan · ~55 s

Thanks, Soham. First, the important part: FactorySim is just an example. FORGE isn't built for factories. It works on any application that has documentation and an API, whether that's a CRM, an ERP or a hospital system. We picked a factory for one reason: you can watch it.

So we built FactorySim, a digital twin of an electronics plant, seen here from above in our Blender model. It has two production lines of three machines, two crossover belts between them, a quality-control gate and finished goods. It's served like any business app: a REST API and sixteen pages of docs, and that's all FORGE gets.

The task: M2's reflow oven overheats (that red glow, with batches piling up in front of it). Recover production without repairing the machine. It only passes if:
- throughput comes back;
- no machine is pushed past capacity;
- quality control is never bypassed;
- M2 stays off.

The answer is buried in the docs: reroute the work across the crossover belt, like this *(point to the fix image)*.

And the same agent, unchanged, also runs a web-shop twin.

## 4 · FORGE at a Glance · Ishan · ~60 s

FORGE at a glance. All five FactorySim objectives pass the hidden verifier, including the overheat recovery: from a broken plant to a verified fix in a little over three minutes. The builder model needs 2.8 gigabytes of GPU memory, and we spend nothing on APIs, because every model runs locally through llama.cpp.

The stack is open-weight and local, and the harness is our own; no agent framework.

Three things make a small model reliable here:
1. Every action it takes is forced into valid JSON by grammars, so it can't produce a malformed step.
2. Code goes into a fixed template one slot at a time, and each slot is checked as it lands.
3. Integrity is built in: generated code runs in sandboxes, tests are locked during repair, and the agent never sees the verifier.

One finding surprised us: the 4-billion-parameter model matched the 9-billion one on clean code and on diagnosing bugs, in half the memory.

> **Handoff:** "Soham, let's show them."

## 5 · Let's Put FORGE to the Test · Soham · ~25 s

Remember your answer from the start? Let's find out. **[CLICK: bet]** Place your bet: will a 4-billion-parameter model pass its own tests on the first try?

This is a real recorded run: a 4B model on one laptop GPU, taking a broken plant to a verified recovery. Watch for three things:
- the agent reading docs it has never seen;
- a failure it has to fix itself;
- the hidden verdict.

Let's put FORGE to the test. **[CLICK: video plays · 1:55]**

---

### Numbers used (all verified)

| Figure | Value |
|---|---|
| FactorySim objectives passing the hidden verifier | 5 / 5 |
| M2 overheat recovery | 196 s, verifier 1.0 |
| Builder model | Qwen3.5 4B Q3_K_M, 2.8 GB of VRAM (GPU memory) |
| 4B vs 9B, prompt eval | clean code slots 93% for both; correct debugger diagnosis 100% for both |
| API spend | $0 |

**Bet answer for Q&A:** no. In the recorded run, the first version passes 8 of 10 staging tests. The debugger finds the broken slot, and the repaired tool then passes the hidden verifier.

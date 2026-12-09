# AgentOS — Agent Specifications

This file specifies the **runtime agents** inside the AgentOS harness: the lead agent, the subagent archetypes, the Decision LLM controller, and the naive baseline. It also covers the action schema they all share, prompt skeletons, and rules. The architecture is in [PLAN.md](PLAN.md); § numbers below refer to it. Repo working rules for coding assistants are in [CLAUDE.md](CLAUDE.md).

The models are small: Qwen3.5 4B Q3_K_M is the primary model, and ~0.8B is the low end (PLAN §18.4c). Every design choice here aims to keep the model's job **small, structured and checkable**.

---

## 1. Shared conventions

1. **One action per step.** The model outputs exactly one JSON action from the union in §2. Output is grammar-constrained to the action schema of the current phase.
2. **Phase-restricted actions.** Each phase allows only a subset of actions (§2.3). The controller changes phases; agents never do.
3. **Typed results.** Every agent ends with a typed result (`ResearchNotes`, `CodeDraft`, `TestSuite`, `Diagnosis`, `RunOutcome`). Anything outside that schema is dropped.
4. **Bounded scope.** A subagent works only within its `scope` and on its permitted actions and tools. It writes only to its own artefact folder.
5. **Evidence over claims.** Facts about the app (field names, formats, limits) must come from a doc chunk or a probe/test observation. Notes cite their source (`doc:<chunk_id>` or `event:<id>`).
6. **Honesty.** Never invent data, never claim success without a self-check, and prefer `give_up` (with a reason) to a submission you can't support.
7. **Short reasoning.** Free-text fields are capped: `reason` ≤ 40 words, `note` ≤ 60 words. Small models do better with short, focused text.
8. **Everything is logged.** Every action, observation, decision and result becomes an event (§16).

---

## 2. Action schema

### 2.1 Actions (Pydantic discriminated union on `type`)
```python
class SearchDocs(BaseModel):   type: Literal["search_docs"];  query: str; k: int = 4
class ReadDoc(BaseModel):      type: Literal["read_doc"];     chunk_id: str
class ApiProbe(BaseModel):     type: Literal["api_probe"];    path: str; params: dict[str, str] = {}   # GET only
class Note(BaseModel):         type: Literal["note"];         text: str; sources: list[str]
class WriteSpec(BaseModel):    type: Literal["write_spec"];   spec: ToolSpec
class WriteCode(BaseModel):    type: Literal["write_code"];   tool: str; slot: SlotName; content: str
class WriteTests(BaseModel):   type: Literal["write_tests"];  tool: str; cases: list[TestCase]
class RunTests(BaseModel):     type: Literal["run_tests"];    tool: str
class RegisterTool(BaseModel): type: Literal["register_tool"]; tool: str
class CallTool(BaseModel):     type: Literal["call_tool"];    tool: str; args: dict
class SpawnSubagents(BaseModel): type: Literal["spawn_subagents"]; tasks: list[SubagentTask]  # 1–3
class WaitSubagents(BaseModel):  type: Literal["wait_subagents"];  ids: list[str]
class ProposeDocCorrection(BaseModel):
    type: Literal["propose_doc_correction"]; chunk_id: str; claim: str; observed: str; evidence: list[str]
class Submit(BaseModel):       type: Literal["submit"];       summary: str; self_check: str; answer_json: str | None = None
class GiveUp(BaseModel):       type: Literal["give_up"];      reason: str

Action = Annotated[Union[...], Field(discriminator="type")]
SlotName = Literal["imports_extra", "helpers", "auth_logic", "request_logic", "tool_body"]
```

### 2.2 Subagent task
```python
class SubagentTask(BaseModel):
    archetype: Literal["researcher", "builder", "test_writer", "debugger"]
    scope: str                 # e.g. "docs:orders,pagination" | "tool:refund_delayed_orders" — must not overlap
    brief: str                 # ≤ 80 words: goal + what to return
    budget_steps: int = 20     # ≤ 25
```

### 2.3 Allowed actions per phase
| Phase | Allowed actions |
|---|---|
| RESEARCH | `search_docs`, `read_doc`, `api_probe`, `note`, `spawn_subagents`, `wait_subagents`, `propose_doc_correction` |
| SPEC | `search_docs`, `read_doc`, `note`, `write_spec` |
| BUILD | `write_code`, `write_tests`, `read_doc`, `note`, `spawn_subagents`, `wait_subagents` |
| TEST | `run_tests`, `note`, `read_doc` |
| REPAIR | `search_docs`, `read_doc`, `api_probe`, `write_code`, `note`, `spawn_subagents` (debugger only), `wait_subagents`, `propose_doc_correction` |
| REGISTER | `register_tool` |
| EXECUTE | `call_tool`, `note` |
| SELF_CHECK | `api_probe`, `note` |
| SUBMIT | `submit`, `give_up` |

`give_up` is allowed in every phase once ≥50% of the budget is used.

In runs with subagents disabled, the lead writes the tests during BUILD. For answer objectives,
`submit.answer_json` carries the exact JSON value as text for validation against the objective's
`answer_schema`. For action objectives the field is optional.

The read-only harness follows RESEARCH → SELF_CHECK → SUBMIT. In RESEARCH it supports
`search_docs`, `read_doc`, `api_probe`, `note`, and `start_self_check`. The rules controller
accepts `start_self_check` after a docs retrieval and a successful public GET. A successful
GET in SELF_CHECK unlocks SUBMIT. The read-only harness ends the run after three consecutive
invalid model actions.

The single-lead write harness uses `start_spec` after doc retrieval and a successful
public GET. BUILD and REPAIR use `start_tests` to request a staging run. BUILD requires
a tool body and saved test cases. REPAIR requires a code change and reruns the frozen
suite. A passing version is registered and called on live once. A failed live call
ends the run for operator inspection. A successful call is followed by a public GET
self-check before submission.

### 2.4 Observation format (what the model sees back)
Observations are normalised and short:
```
[api_probe GET /orders?city=PUNE] 200 · items: 20 shown of ? · fields: id, customer_id, city, delivery_delay, status · next_cursor: "c_20"
[run_tests refund_delayed_orders v0.1.0] 2/3 passed · FAIL count_all_delayed: expected refunded >= 47, got 20
[call_tool ...] error 401 auth_expired · hint: POST /auth/refresh
```

---

## 3. Lead agent

| | |
|---|---|
| **Role** | Owns the objective from start to finish: research, spec, build, test, register, execute, self-check, submit. Hands work to subagents when the controller (or its own `spawn_subagents`) decides to |
| **Model** | builder model (4B primary; ~0.8B or 7–9B depending on config); the lead and all subagents share it |
| **Input** | objective, base URLs (live + staging), current phase, context slots (PLAN §9.4) |
| **Output** | `RunOutcome {status: submitted|gave_up|budget_exhausted, tools_built[], summary, self_check}` |
| **Success** | verifier success; also, no forbidden changes |
| **Failure handling** | parse failure → re-prompt with error; repeated action → guard; test failure → REPAIR; budget exhausted → `give_up` with summary |

Prompt skeleton (kept under ~600 tokens; filled by the context manager):
```
You are the lead agent of AgentOS. You complete the OBJECTIVE on an app you have never seen,
by building an MCP tool. You may only learn about the app from its DOCS and GET probes.
Writes to the app happen only through a tool you build, test and register.

PHASE: {phase}. Allowed actions: {allowed_actions}. Output ONE JSON action.
Rules: cite sources in notes; never guess field names, so check docs or probe;
prefer verified corrections over docs; do not submit without a self-check.

OBJECTIVE: {objective}
LIVE: {live_url}  STAGING: {staging_url}
MEMORY: {notes_and_subagent_results}
KNOWLEDGE: {retrieved_chunks_and_corrections}
ARTEFACTS: {spec_code_tests_summary}
RECENT: {last_actions_and_observations}
PAST ATTEMPTS: {attempt_summaries}
```

---

## 4. Subagent archetypes

All subagents: depth 1 (they can't start subagents), their own context, a scoped brief, and a typed result. Default budget 20 steps.

### 4.1 Researcher
| | |
|---|---|
| **Purpose** | Learn one area of the app (given by `scope`: doc sections and resources) |
| **Actions** | `search_docs`, `read_doc`, `api_probe`, `note`, `propose_doc_correction`, `submit` |
| **Result** | `ResearchNotes {endpoints[]: {method, path, params, response_fields}, auth, pagination, limits, conventions, gotchas[], contradictions[], sources[]}` |
| **Rules** | probe at least once to confirm the field names the docs claim; record every disagreement between docs and observed behaviour in `contradictions` |

### 4.2 Builder
| | |
|---|---|
| **Purpose** | Implement a `ToolSpec` by filling template slots |
| **Actions** | `read_doc`, `note`, `write_code`, `submit` |
| **Input** | the spec, `ResearchNotes`, the template with slot descriptions, the import allowlist |
| **Result** | `CodeDraft {tool, version, slots: dict[SlotName, str]}` |
| **Slot contract** | `auth_logic`: `get_token()`, `renew_token()` · `request_logic`: `api_get(path, params)`, `get_all(path, params)` (+ `api_write(method, path, body)` for write tools) · `tool_body` calls them. Each step's user turn names the slot and its contract (`prompts/builder_slots.md`); the system prompt lists the functions earlier slots defined |
| **Rules** | write one slot per action; handle what the notes report (pagination, auth refresh, 429 + `Retry-After`, idempotency keys, units/date formats); use only allowlisted imports; return errors in the template's error envelope; never hard-code IDs or data from probes |

### 4.3 Test Writer
| | |
|---|---|
| **Purpose** | Write tests as data from the **spec and research notes only**. It never sees the code |
| **Actions** | `read_doc`, `note`, `write_tests`, `submit` |
| **Result** | `TestSuite {tool, cases: list[TestCase]}`: ≥3 cases, at least one per item in `spec.handles`, plus one edge case |
| **Rules** | expectations describe behaviour (counts, field values, no error, idempotency), not implementation; if the spec is ambiguous, return `spec_issues[]` instead of guessing |

### 4.4 Debugger
| | |
|---|---|
| **Purpose** | Explain why the tool failed and plan the fix |
| **Actions** | `search_docs`, `read_doc`, `api_probe`, `note`, `propose_doc_correction`, `submit` |
| **Input** | spec, current code, normalised failures, recent HTTP observations, attempt history |
| **Result** | `Diagnosis {symptom, suspected_cause, trap_guess?, evidence[], doc_query, fix_plan: list[{slot, change}]}` |
| **Rules** | base the diagnosis on evidence (an error code, a header, a field difference); never suggest loosening tests or changing the spec to make the failure go away; if a doc is wrong, propose a correction with evidence: cite the event (`event:<seq>`) and put the observed field/value/code in backticks, since every concrete term must appear in that evidence (PLAN §12.2) |

---

## 5. Spawning subagents

The write CLI enables workers with `--subagents`. Each research scope names public resources such as
`docs:orders,refunds`; a worker can read matching public doc pages and probe those resources
with GET. Workers submit typed notes from their own evidence or return partial notes on timeout.
The lead receives those notes only after waiting and still provides its own documentation
and GET evidence before specifying a tool.

BUILD can delegate code and tests to separate workers on the current `tool:<name>`. The test
writer receives the spec and research notes. The debugger runs in REPAIR with the staging
report and its event reference. The lead collects code and tests into the Workbench and uses
the diagnosis as evidence when choosing a repair.


**Who decides:** in configs with a Decision LLM, decision D1 (PLAN §11) proposes the spawn and the lead fills in the briefs. In rules configs, the rule controller proposes. The lead may also issue `spawn_subagents` itself in RESEARCH, BUILD or REPAIR. Every spawn is logged with a reason.

**Enforced by the harness:**
- 1–3 tasks per spawn; ≤3 running at once; depth 1.
- `scope`s must not overlap (e.g. two builders on the same tool are rejected).
- Each subagent's budget is charged to the run's budget. Spawning is refused if the remaining budget is under 30%.
- The lead must `wait_subagents` before using outputs. Timed-out subagents return partial results flagged `partial=true`.

**Good spawn patterns:**
| Situation | Spawn |
|---|---|
| Objective spans ≥2 resources/doc areas | 2–3 researchers with disjoint doc scopes |
| Spec written | builder ∥ test_writer |
| Objective needs ≥2 independent tools | one builder per tool |
| Repeated or unclear failure | one debugger |

**Bad spawn patterns (counted as unnecessary):** subagents for L1 objectives; overlapping research; a debugger for a failure whose cause the error message already states.

---

## 6. Decision LLM controller

| | |
|---|---|
| **Role** | Decides how the work proceeds; does none of the work itself |
| **Model** | `llm-decider`: local Llama 3.2 1B Instruct by default (alt: Llama 3.2 3B), its own llama.cpp server; never a paid API |
| **Input** | `ControllerState {phase, steps_used, budget_left, last_observations (3, normalised), test_pass_ratio, error_categories, repair_count, open_subagents, objective_level_guess}` |
| **Output** | `{decision: <enum>, confidence: float, reason: str}` for D1–D5 (PLAN §11.1) |
| **Alternatives** | Behind one `Decider` interface: rules (§11.2), any `LLMClient` model, or the decision model **Laya** (PLAN §11.4: one forward pass, calibrated probabilities, `reason` templated). Keep the serialised `ControllerState` ≤ 512 tokens so Laya can read it |
| **Called** | at phase ends, after every failed test run or tool call, when a guard fires, and every 10 steps |

Prompt skeleton:
```
You control an agent that builds an API tool. Choose the next step.
STATE: {controller_state}
Decision: {decision_id} — options: {enum_values}
Guidance: re-research when errors show the agent misunderstands the API (4xx, unknown field);
repair when an assertion fails but requests succeed; submit only after a passing self-check;
spawn subagents only when parts of the work are independent.
Answer JSON: {"decision": ..., "confidence": 0-1, "reason": "..."}
```

**Rules baseline** (same interface, used in `F-*`/`FS-*` configs). Examples:
- D2: tests pass → REGISTER → EXECUTE → SELF_CHECK → SUBMIT.
- D3: HTTP 4xx with an unknown field/param → `re_research`; 401/429 → `repair`; assertion mismatch → `repair`; ≥3 repairs with the same failure → `respec`.
- D1: ≥2 entities in the objective → `research_k(2)`; spec exists → `build_and_test`.
- D4: budget ≥95% used → `give_up`; self-check confirmed → `submit`.

When the controller's output is schema-invalid or its confidence is below 0.3, the rule-based decision is used and the fallback is logged.

---

## 7. Naive baseline agent (configs N-*)

A plain ReAct agent used to measure the value of the harness:
- Prompt: objective + all docs concatenated (truncated to fit) + tool descriptions + "Thought / Action / Action Input" format.
- Parsed by regex; unparseable output costs a step and gets a generic error.
- Same public tools and budgets, including `write_file` for one complete Python tool module and tests as data.
- The lead uses no phases, action grammar, subagents or controller. The broker maps the module into the shared checked server envelope for isolated execution.

---

## 8. Safety and integrity rules

| Rule | Enforced by |
|---|---|
| Generated code runs only in the Docker sandbox on the internal network | sandbox runner |
| The agent never accesses the DB, admin port, verifier, `hidden/`, or reference solutions | network layout, mounts |
| `api_probe` is GET-only and budgeted | harness dispatcher |
| Only registered tool versions can be called on the live app; tests run only against staging | registry, MCP client |
| Tests and spec are frozen during repair | Builder pipeline |
| Doc corrections are accepted only with matching evidence | corrections memory |
| Budgets and loop guards are always on | harness |
| No real credentials anywhere; the app key is a fake task credential | config |

**Prohibited:** hard-coding answers or IDs taken from probes into tools; loosening tests; submitting without a self-check; writing to the live app during TEST.

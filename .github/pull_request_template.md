## What
<!-- One or two lines; name the TEAM task (I# / S#) and the PLAN section it implements. -->

## Checklist
- [ ] `uv run pytest` and `uv run ruff check .` pass locally (CI runs them too)
- [ ] TASK.md row updated (status, PR number, note); PLAN.md updated if the design moved
- [ ] Shared contracts (`agentos/schemas/`, `LLMClient`, `Workbench`, `EnvManager`): fakes updated and the other person flagged below
- [ ] Docker / LLM tests run where relevant: `AGENTOS_RUN_DOCKER=1 uv run pytest -m docker`, `AGENTOS_RUN_LLM=1 uv run pytest -m llm`
- [ ] Commits are by Ishan or Soham only: no AI co-author or "Generated with" lines

## For the other track
<!-- Anything the other person must know or change. "None" is fine. -->

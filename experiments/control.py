"""Serve the local operator API with a Docker environment or recorded demo (PLAN §17)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

import uvicorn

from agentos.api import ROOT, OperatorResult, create_app
from agentos.apps import find_objective
from agentos.env.docker_manager import DockerEnvManager
from agentos.env.fake_manager import FakeEnvManager
from agentos.events import Event
from agentos.llm.dotenv import load_dotenv
from experiments.executors import _hidden_verify
from experiments.grid import load_configs

FIXTURES = ROOT / "tests" / "fixtures" / "llm"


def build_app(data_dir: Path, *, replay_demo: bool = False, fixtures: Path = FIXTURES, playbook: bool = False):
    if replay_demo:
        manager = FakeEnvManager()
        entries = json.loads((fixtures / "manifest.json").read_text(encoding="utf-8"))
        # the demo replays the primary 4B recording when there is one, else the 0.8B one
        recordings = {entry["objective"]: entry for model in ("builder-small", "builder-medium")
                      for entry in entries if entry["model"] == model}

        async def replay(request, session_id, emit):
            entry = recordings.get(request.objective_id)
            if entry is None:
                raise ValueError("No recorded fixture for this objective")
            manager.mark(request.env_id, "RUNNING")
            emitted = False
            for line in (ROOT / entry["log"]).read_text(encoding="utf-8").splitlines():
                event = Event.model_validate_json(line)
                emit(event.model_copy(update={"session_id": session_id}))
                emitted |= event.type in {"run.submitted", "run.gave_up"}
                await asyncio.sleep(0.04)
            if not emitted:
                raise ValueError("The recording has no terminal event")
            manager.mark(request.env_id, "SUBMITTED")
            manager.mark(request.env_id, "VERIFIED")
            return OperatorResult(outcome=entry["status"], answer=entry["answer"],
                                  verifier={"success": entry["verifier_success"], "source": "recorded fixture"})

        # recorded env.twin events (FactorySim) animate the twin; do not add live twin events on top
        return create_app(manager, replay, data_dir=data_dir, twin_events=False)

    manager = DockerEnvManager(results_dir=data_dir / "_harness",
                               harness_image=os.environ.get("AGENTOS_HARNESS_IMAGE", "agentos/harness:dev"))  # a private tag for testing harness changes without retagging the shared image
    configs = load_configs()

    async def run(request, session_id: UUID, emit):
        state = await manager.status(request.env_id)
        config = configs.get(state.agent.config) if state.agent else None
        _, entry = find_objective(request.objective_id)
        is_write = entry["kind"] == "action"
        env = manager.simenv(request.env_id, "live")
        before = await env.snapshot()
        outcome = await manager.run_objective(
            request.env_id, request.objective_id, session_id=session_id, on_event=emit,
            decision_model=bool(is_write and config and config.controller == "llm"),
            research_subagents=bool(is_write and config and config.subagents),
            mode=config.harness if config else "full",
        )
        if outcome.events_path:
            for line in Path(outcome.events_path).read_text(encoding="utf-8").splitlines():
                emit(Event.model_validate_json(line))
        if outcome.error or outcome.status is None:
            raise RuntimeError(outcome.error or "The isolated harness returned no outcome")
        if settle := int(entry.get("settle_ticks", 0)):  # FactorySim: let the plant react before judging
            await env.tick(settle)
        after = await env.snapshot()
        verdict = _hidden_verify(request.objective_id, before, after, outcome.answer)
        manager.mark(request.env_id, "VERIFIED")
        return OperatorResult(outcome=outcome.status, answer=outcome.answer,
                              verifier=verdict.model_dump(mode="json"), registry_path=outcome.registry_path)

    async def stats(env_id):
        state = await manager.simenv(env_id, "live").stats()
        return {"request_count": state.request_seq, **state.stats}

    return create_app(manager, run, data_dir=data_dir, stats=stats, demo_playbook=playbook)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "control")
    parser.add_argument("--replay-demo", action="store_true", help="Use recorded run fixtures and a fake environment")
    parser.add_argument("--playbook", action="store_true",
                        help="DEMO ONLY: agents follow the scripted demo directions (agentos/harness/playbooks/)")
    args = parser.parse_args()
    load_dotenv()  # BASETEN_* for the opt-in cloud provider; the key stays in this process and the gateway container
    uvicorn.run(build_app(args.data_dir, replay_demo=args.replay_demo, playbook=args.playbook),
                host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()

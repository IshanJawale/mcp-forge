"""Recording session (TEAM.md I16): live runs on the GPU, saved as replayable fixtures for both tracks.

Ishan's laptop only. Start ShopSim and ONE GPU profile first, then record with the matching model key:

    docker compose up -d simapp-live
    docker compose -f docker-compose.yml -f docker-compose.gpu.yml --env-file config/gpu-small.env --profile inference up -d
    uv run python -m experiments.record --model builder-small

Each objective: reset the live app (seed 42, v1) → clean-start check → read-only harness with the real
docs index → hidden verifier. The event log goes to tests/fixtures/llm/<model>/<objective>.jsonl and
the outcome to tests/fixtures/llm/manifest.json. tests/agentos/test_recordings.py replays every entry.
Failed runs are kept too: they are what prompt and controller work needs to improve.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import yaml

from agentos.__main__ import ROOT, load_objective
from agentos.env import SimEnv
from agentos.events import EventBus, JsonlSink
from agentos.harness.readonly import ReadOnlyHarness
from agentos.harness.shop_probe import ShopProbe
from agentos.llm import LLMClient, ModelsConfig
from agentos.rag import EvidenceLog, HybridDocs
from hidden.shopsim.objectives import verify  # operator side: the verifier never reaches the agent
from simapp.config import SimAppConfig

FIXTURES = ROOT / "tests" / "fixtures" / "llm"
SEED, VERSION = 42, "v1"


def answer_objectives() -> list[str]:
    catalogue = yaml.safe_load((ROOT / "simapp/objectives/shopsim.yaml").read_text(encoding="utf-8"))
    return [o["id"] for o in catalogue["objectives"] if o["kind"] == "answer"]


async def record_one(objective_id: str, model_key: str, config: ModelsConfig, docs: HybridDocs) -> dict:
    objective = load_objective(objective_id)
    log = FIXTURES / model_key / f"{objective_id}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.unlink(missing_ok=True)
    async with SimEnv.local("live", verifier=verify) as env:
        await env.reset(seed=SEED, version=VERSION)
        clean = await env.clean_start(SEED)
        if not clean.ok:
            raise RuntimeError(f"app not clean before {objective_id}: {clean.problems}")
        await env.begin()
        evidence = EvidenceLog(JsonlSink(log))
        events = EventBus(uuid4(), evidence)
        llm = LLMClient(config, model_key, events=events)
        docs.reset_corrections()  # independent trials (PLAN §12.2)
        docs.evidence = evidence.get
        async with httpx.AsyncClient(base_url=env.public_url, trust_env=False, timeout=10) as http:
            outcome = await ReadOnlyHarness(llm, docs, ShopProbe(http, SimAppConfig(version=VERSION)), events).run(objective)
        answer = json.loads(outcome.answer_json) if outcome.answer_json is not None else None
        verdict = await env.verify(objective_id, answer)
        stats = await env.stats()
    settings = config.models[model_key]
    return {
        "objective": objective_id, "model": model_key, "checkpoint": settings.checkpoint,
        "quantization": settings.quantization, "sha256": settings.sha256, "seed": SEED, "version": VERSION,
        "docs": "hybrid", "log": log.relative_to(ROOT).as_posix(), "status": outcome.status, "answer": answer,
        "verifier_success": verdict.success, "llm_calls": sum(1 for _ in _llm_calls(log)),
        "app_requests": stats.request_seq,
    }


def _llm_calls(log: Path):
    for line in log.read_text(encoding="utf-8").splitlines():
        if '"type":"llm.call"' in line:
            yield line


def save_manifest(entries: list[dict]) -> None:
    path = FIXTURES / "manifest.json"
    current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    keyed = {(e["model"], e["objective"]): e for e in current}
    keyed.update({(e["model"], e["objective"]): e for e in entries})
    path.write_text(json.dumps(sorted(keyed.values(), key=lambda e: (e["model"], e["objective"])), indent=2) + "\n",
                    encoding="utf-8")


async def main(model_key: str, objectives: list[str]) -> None:
    config = ModelsConfig.load(ROOT / "config/models.yaml")
    docs = HybridDocs()
    entries = []
    for objective_id in objectives:
        entry = await record_one(objective_id, model_key, config, docs)
        print(json.dumps({k: entry[k] for k in ("objective", "status", "answer", "verifier_success", "llm_calls")}))
        entries.append(entry)
    save_manifest(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m experiments.record")
    parser.add_argument("--model", required=True, help="config/models.yaml key matching the loaded GPU profile")
    parser.add_argument("--objective", action="append", help="repeatable; default: every answer objective")
    args = parser.parse_args()
    asyncio.run(main(args.model, args.objective or answer_objectives()))

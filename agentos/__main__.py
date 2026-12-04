"""Command-line entry point for public ShopSim answer objectives. Owner: Soham (TEAM.md)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import yaml
from pydantic import ValidationError

from agentos.events import EventBus, JsonlSink
from agentos.harness.readonly import AnswerObjective, ReadOnlyHarness
from agentos.harness.shop_probe import ShopProbe
from agentos.llm import LLMClient, ModelsConfig
from agentos.rag import FakeDocs, HybridDocs
from simapp.config import SimAppConfig

ROOT = Path(__file__).resolve().parents[1]


def load_objective(objective_id: str) -> AnswerObjective:
    catalogue = yaml.safe_load((ROOT / "simapp/objectives/shopsim.yaml").read_text(encoding="utf-8"))
    for entry in catalogue["objectives"]:
        if entry["id"] == objective_id:
            if entry["kind"] != "answer":
                raise ValueError("This command supports read-only answer objectives")
            return AnswerObjective.model_validate(entry)
    raise ValueError(f"Unknown ShopSim objective: {objective_id}")


def _app_origin(value: str) -> str:
    url = httpx.URL(value)
    if (
        url.scheme != "http" or url.host not in {"127.0.0.1", "localhost", "::1", "simapp-live"}
        or url.userinfo or url.path != "/" or url.query or url.fragment
    ):
        raise argparse.ArgumentTypeError("Use the HTTP origin of a local ShopSim public API")
    return str(url)


async def _run(args: argparse.Namespace) -> int:
    objective = load_objective(args.objective)
    config = ModelsConfig.load(args.models)
    if args.model not in config.models:
        raise ValueError(f"Model key is absent from {args.models}: {args.model}")
    session = uuid4()
    log = args.log_dir / f"{session}.jsonl"
    events = EventBus(session, JsonlSink(log))
    llm = LLMClient(config, args.model, events=events)
    async with httpx.AsyncClient(base_url=args.app_url, trust_env=False, timeout=10) as http:
        probe = ShopProbe(http, SimAppConfig(version=args.version))
        docs = HybridDocs() if args.docs == "hybrid" else FakeDocs()
        outcome = await ReadOnlyHarness(llm, docs, probe, events).run(objective)
    print(json.dumps({
        "objective": objective.id,
        "status": outcome.status,
        "answer": json.loads(outcome.answer_json) if outcome.answer_json is not None else None,
        "summary": outcome.summary,
        "self_check": outcome.self_check,
        "events": str(log.resolve()),
    }))
    return 0 if outcome.status == "submitted" else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m agentos")
    subcommands = parser.add_subparsers(required=True)
    run = subcommands.add_parser("run", help="Run a read-only ShopSim objective")
    run.add_argument("--objective", required=True)
    run.add_argument("--app-url", type=_app_origin, default="http://127.0.0.1:8000")
    run.add_argument("--version", choices=["v1", "v2"], default="v1")
    run.add_argument("--models", type=Path, default=ROOT / "config/models.yaml")
    run.add_argument("--model", default="builder-small")
    run.add_argument("--docs", choices=["hybrid", "fake"], default="hybrid",
                     help="hybrid = BM25 + bge-small + RRF (PLAN §12.1); fake = keyword overlap")
    run.add_argument("--log-dir", type=Path, default=Path("data/runs"))
    args = parser.parse_args()
    try:
        return asyncio.run(_run(args))
    except (OSError, ValidationError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

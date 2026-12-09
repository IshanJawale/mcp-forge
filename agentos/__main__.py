"""Command-line entry point for public ShopSim objectives. Owner: Soham (TEAM.md)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from pydantic import ValidationError

from agentos.apps import app_profile, find_objective
from agentos.builder.sandboxed import SandboxWorkbench
from agentos.builder.static_checks import check_slot
from agentos.controller import LLMDecider
from agentos.events import EventBus, JsonlSink
from agentos.harness.factory_probe import FactoryProbe
from agentos.harness.playbook import load_playbook
from agentos.harness.readonly import AnswerObjective, ReadOnlyHarness
from agentos.harness.session import RunBudget
from agentos.harness.shop_probe import ShopProbe
from agentos.harness.write import ActionObjective, WriteBudget, WriteHarness
from agentos.llm import LLMClient, ModelsConfig
from agentos.naive import NaiveHarness
from agentos.rag import FakeDocs, HybridDocs
from agentos.rag.corrections import EvidenceLog
from agentos.registry import Registry
from agentos.sandbox.service import RemoteBroker
from simapp.config import SimAppConfig

ROOT = Path(__file__).resolve().parents[1]


def _load_objective(objective_id: str) -> AnswerObjective | ActionObjective:
    _, entry = find_objective(objective_id)
    objective_model = AnswerObjective if entry["kind"] == "answer" else ActionObjective
    return objective_model.model_validate(entry)


def _probe(app: str, http: httpx.AsyncClient, version: str) -> ShopProbe | FactoryProbe:
    """The GET-only public-API probe for the objective's app."""
    if app == "factorysim":
        return FactoryProbe(http, app_profile(app).api_key)
    return ShopProbe(http, SimAppConfig(version=version))


def load_objective(objective_id: str) -> AnswerObjective:
    """Load an answer objective for the read-only recorder and replay harness."""
    objective = _load_objective(objective_id)
    if isinstance(objective, ActionObjective):
        raise ValueError("This command supports read-only answer objectives")
    return objective


def _app_origin(value: str) -> str:
    url = httpx.URL(value)
    if (
        url.scheme != "http" or url.host not in {"127.0.0.1", "localhost", "::1", "simapp-live"}
        or url.userinfo or url.path != "/" or url.query or url.fragment
    ):
        raise argparse.ArgumentTypeError("Use the HTTP origin of a local ShopSim public API")
    return str(url)


async def _run(args: argparse.Namespace) -> int:
    objective = _load_objective(args.objective)
    app, _ = find_objective(args.objective)
    config = ModelsConfig.load(args.models)
    if args.model not in config.models:
        raise ValueError(f"Model key is absent from {args.models}: {args.model}")
    if args.research_subagents and not isinstance(objective, ActionObjective):
        raise ValueError("Research subagents are available for write objectives")
    if args.harness == "naive" and (args.decision_model or args.research_subagents or args.escalation_model):
        raise ValueError("The naive harness has no controller or subagents")
    if args.escalation_model is not None:
        if not isinstance(objective, ActionObjective) or args.escalation_model not in config.models:
            raise ValueError("Select a configured escalation model for a write objective")
        if config.models[args.escalation_model].base_url == config.models[args.model].base_url:
            raise ValueError("The escalation model needs a separate local inference endpoint")
    if args.decision_model is not None:
        if not isinstance(objective, ActionObjective):
            raise ValueError("The decision model is available for write objectives")
        if args.decision_model not in config.models:
            raise ValueError(f"Decision model key is absent from {args.models}: {args.decision_model}")
    session = args.session_id or uuid4()
    log = args.log_dir / f"{session}.jsonl"
    budget_type = WriteBudget if isinstance(objective, ActionObjective) else RunBudget
    budget = budget_type.model_validate({name: getattr(args, name) for name in ("steps", "generated_tokens", "probes", "time_s")
                                         if getattr(args, name) is not None})
    workbench = None
    registry_path = None
    if isinstance(objective, ActionObjective):
        broker_url = os.getenv("AGENTOS_BROKER_URL")
        broker_session = os.getenv("AGENTOS_SESSION")
        if not broker_url or not broker_session:
            raise ValueError("Write objectives require the isolated session broker (AGENTOS_BROKER_URL and AGENTOS_SESSION)")
        url = httpx.URL(broker_url)
        if (url.scheme != "http" or url.host not in {"broker", "localhost", "127.0.0.1", "::1"}
                or url.userinfo or url.path != "/" or url.query or url.fragment):
            raise ValueError("Use the HTTP origin of the local session broker")
        workbench = SandboxWorkbench(broker_session, RemoteBroker(broker_url), RemoteBroker(broker_url, "live"),
                                     checker=check_slot)
        if args.harness == "full":
            registry_path = log.with_suffix(".sqlite")
    evidence = EvidenceLog(JsonlSink(log))
    events = EventBus(session, evidence)
    llm = LLMClient(config, args.model, events=events)
    decider = (LLMDecider(LLMClient(config, args.decision_model, events=events, agent_id="controller"))
               if args.decision_model else None)
    escalation = ((args.escalation_model, LLMClient(config, args.escalation_model, events=events))
                  if args.escalation_model else None)
    async with httpx.AsyncClient(base_url=args.app_url, trust_env=False, timeout=10) as http:
        probe = _probe(app, http, args.version)
        docs = (HybridDocs(app, evidence=evidence.get, version=args.version) if args.docs == "hybrid"
                else FakeDocs(evidence_check=lambda *_: False))
        if args.harness == "naive":
            outcome = await NaiveHarness(llm, docs, probe, events, corpus=app_profile(app).docs_dir,
                                         budget=budget, workbench=workbench).run(objective)
        elif isinstance(objective, AnswerObjective):
            outcome = await ReadOnlyHarness(llm, docs, probe, events, budget=budget).run(objective)
        else:
            assert workbench is not None and registry_path is not None
            research_model_for = None
            if args.research_subagents:
                def research_model_for(agent_id: str) -> LLMClient:
                    return LLMClient(config, args.model, events=events, agent_id=agent_id)

            outcome = await WriteHarness(
                llm, docs, probe, workbench, events, budget=budget, registry=Registry(registry_path), model_name=args.model,
                run_config={"app": app, "docs": args.docs, "app_version": args.version, "decision_model": args.decision_model,
                            "research_subagents": args.research_subagents, "escalation_model": args.escalation_model},
                decider=decider, research_model_for=research_model_for,
                research_probe_for=lambda: _probe(app, http, args.version), escalation=escalation,
                research_probe_path=app_profile(app).probe_path,
                playbook=load_playbook(app, args.objective) if args.playbook else None,
            ).run(objective)
    print(json.dumps({
        "objective": objective.id,
        "status": outcome.status,
        "answer": json.loads(outcome.answer_json) if outcome.answer_json is not None else None,
        "summary": outcome.summary,
        "self_check": outcome.self_check,
        "events": str(log.resolve()),
        **({"registry": str(registry_path.resolve())} if registry_path is not None else {}),
    }))
    return 0 if outcome.status == "submitted" else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m agentos")
    subcommands = parser.add_subparsers(required=True)
    run = subcommands.add_parser("run", help="Run a ShopSim objective")
    run.add_argument("--objective", required=True)
    run.add_argument("--app-url", type=_app_origin, default="http://127.0.0.1:8000")
    run.add_argument("--version", choices=["v1", "v2"], default="v1")
    run.add_argument("--models", type=Path, default=ROOT / "config/models.yaml")
    run.add_argument("--model", default="builder-small")
    run.add_argument("--harness", choices=["full", "naive"], default="full")
    run.add_argument("--steps", type=int)
    run.add_argument("--generated-tokens", type=int)
    run.add_argument("--probes", type=int)
    run.add_argument("--time-s", type=int)
    run.add_argument("--decision-model", help="Optional local model key for write-workflow decisions")
    run.add_argument("--subagents", "--research-subagents", dest="research_subagents", action="store_true",
                     help="Enable scoped workers on write objectives")
    run.add_argument("--playbook", action="store_true",
                     help="DEMO ONLY: follow the app's scripted demo directions (agentos/harness/playbooks/); "
                          "never for experiment results")
    run.add_argument("--escalation-model", help="Optional second local model for write repair escalation")
    run.add_argument("--docs", choices=["hybrid", "fake"], default="hybrid",
                     help="hybrid = BM25 + bge-small + RRF (PLAN §12.1); fake = keyword overlap")
    run.add_argument("--log-dir", type=Path, default=Path("data/runs"))
    run.add_argument("--session-id", type=UUID, help="Use the Control API's event session ID")
    args = parser.parse_args()
    try:
        return asyncio.run(_run(args))
    except (OSError, ValidationError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

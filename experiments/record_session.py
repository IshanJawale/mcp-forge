"""Record one real Control API session as a replay fixture (PLAN §17.5; demo recordings, GPU laptop).

Drives the same path as the demo: launch the objective's app (FactorySim with its fault scenario) → launch the
isolated agent → start the session → wait for the verdict. The session log (agent events, env.twin snapshots,
verifier result) is copied to tests/fixtures/llm/<model>/<objective>.jsonl and added to the replay manifest.

    uv run python -m experiments.record_session --objective factorysim-recover-m2-overheat --config FSD-M
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from pathlib import Path

import httpx

from agentos.api import ROOT
from agentos.apps import find_objective
from agentos.events import Event
from agentos.llm import ModelsConfig
from experiments.control import FIXTURES, build_app
from experiments.grid import load_configs

SHOWN = {"phase.changed", "decision.made", "subagent.spawned", "subagent.completed", "tool.spec_written", "tool.code_written",
         "tool.static_check", "tool.test_run", "tool.diagnosis", "tool.repair", "tool.registered", "tool.called",
         "tool.result", "action.rejected", "run.submitted", "run.gave_up",
         "verifier.result"}


def line(event: Event) -> str:
    keys = ("phase", "slot", "tool", "version", "passed", "summary", "success", "score", "reason", "role", "status")
    detail = {k: event.payload[k] for k in keys if k in event.payload}
    return f"[{event.seq:>4}] {event.type} {event.phase or ''} {json.dumps(detail, default=str)[:160]}"


async def record(objective: str, config_name: str, data_dir: Path, keep: bool, budgets: dict[str, int],
                 playbook: bool = False) -> dict:
    app_name, entry = find_objective(objective)
    config = load_configs()[config_name]
    control = build_app(data_dir)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=control), base_url="http://control",
                                 timeout=600) as client, control.router.lifespan_context(control):
        env = (await client.post("/environments", json={"app": app_name, "scenario": entry.get("scenario", [])})).json()
        print(f"environment {env['env_id']}: {env['state']} {env.get('error') or ''}", flush=True)
        env_id = env["env_id"]
        try:
            agent = (await client.post(f"/environments/{env_id}/agent",
                                       json={"model": config.model, "config": config_name, "budgets": budgets,
                                             "playbook": playbook})).json()
            print(f"agent: {agent['state']} {agent.get('error') or ''}", flush=True)
            session = (await client.post("/sessions", json={"env_id": env_id, "objective_id": objective})).json()
            sid = session["session_id"]
            log, shown = data_dir / sid / "events.jsonl", 0
            while True:
                status = (await client.get(f"/sessions/{sid}")).json()
                lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
                for raw in lines[shown:]:
                    event = Event.model_validate_json(raw)
                    if event.type in SHOWN:
                        print(line(event), flush=True)
                shown = len(lines)
                if status["status"] != "RUNNING":
                    break
                await asyncio.sleep(2)
            result = (await client.get(f"/sessions/{sid}/result")).json()
            print(f"session {status['status']} {status.get('error') or ''}", flush=True)
            return {"log": log, "status": status, "result": result, "entry": entry}
        finally:
            if not keep:
                await client.delete(f"/environments/{env_id}")


def save(objective: str, config_name: str, run: dict, playbook: bool = False) -> None:
    model_key = load_configs()[config_name].model
    model = ModelsConfig.load(ROOT / "config" / "models.yaml").models[model_key]
    dest = FIXTURES / model_key / f"{objective}.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(run["log"], dest)
    events = [Event.model_validate_json(raw) for raw in dest.read_text(encoding="utf-8").splitlines()]
    result = run["result"] or {}
    verifier = result.get("verifier") or {}
    manifest_path = FIXTURES / "manifest.json"
    manifest = [e for e in json.loads(manifest_path.read_text(encoding="utf-8"))
                if not (e["objective"] == objective and e["model"] == model_key)]
    manifest.append({
        "objective": objective, "model": model_key, "config": config_name, "checkpoint": model.checkpoint,
        "quantization": model.quantization, "sha256": model.sha256, "seed": 42, "version": "v1", "docs": "hybrid",
        "log": dest.relative_to(ROOT).as_posix(), "status": result.get("outcome"), "answer": result.get("answer"),
        "verifier_success": bool(verifier.get("success")),
        "playbook": playbook,  # a scripted demo run (PLAN §10.6), not an experiment result
        "llm_calls": sum(e.type == "llm.call" for e in events),
        "app_requests": sum(e.type in {"api.probe", "tool.called"} for e in events),
    })
    manifest_path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"saved {dest.relative_to(ROOT)} ({len(events)} events); manifest updated", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--objective", required=True)
    ap.add_argument("--config", default="FSD-M")
    ap.add_argument("--data-dir", type=Path, default=ROOT / "data" / "recordings")
    ap.add_argument("--keep", action="store_true", help="keep the environment for inspection")
    ap.add_argument("--tokens", type=int, default=40000, help="generated-token budget (lead + subagents)")
    ap.add_argument("--steps", type=int, default=80, help="lead step budget")
    ap.add_argument("--time-s", type=int, default=600, help="wall-time budget in seconds")
    ap.add_argument("--no-save", action="store_true", help="don't write the fixture or manifest")
    ap.add_argument("--playbook", action="store_true", help="DEMO ONLY: follow the scripted demo directions")
    ap.add_argument("--save-failed", action="store_true", help="also save a run the verifier failed")
    args = ap.parse_args()
    run = asyncio.run(record(args.objective, args.config, args.data_dir, args.keep,
                             {"tokens": args.tokens, "steps": args.steps, "time_s": args.time_s}, args.playbook))
    verdict = (run["result"] or {}).get("verifier") or {}
    if not args.no_save and (verdict.get("success") or args.save_failed):  # the demo replays passing runs
        save(args.objective, args.config, run, args.playbook)


if __name__ == "__main__":
    main()

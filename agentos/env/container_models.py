"""Point `config/models.yaml` at the LLM servers' aliases on the agent network (PLAN §17.2, TEAM I14).

`config/models.yaml` stays the only place for checkpoints, checksums and sampling params (CLAUDE.md).
Its endpoints are loopback for host-side development; inside the harness container the servers are
reachable as `<model>:8080` on `agent_<sid>` (the `model` field doubles as the network alias). This
rewrites only `base_url` and writes the result to a writable path (the image root is read-only).

    python -m agentos.env.container_models [--src config/models.yaml] [--dst /work/models.yaml]
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

import yaml

PORT = 8080  # llama-server's port inside its container (compose maps the decider to 8081 on the host only)


def containerize(config: dict[str, Any], port: int = PORT) -> dict[str, Any]:
    """Keep the models served on the agent network (`model` is a llama.cpp alias such as llm-builder); host-only
    entries (e.g. an Ollama tag like `name:tag`) are unreachable from the harness and are left out."""
    out = {**config, "models": {}}
    for key, model in config["models"].items():
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(model["model"])):
            out["models"][key] = {**model, "base_url": f"http://{model['model']}:{port}/v1"}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--src", type=Path, default=Path("config/models.yaml"))
    parser.add_argument("--dst", type=Path, default=Path("/work/models.yaml"))
    args = parser.parse_args(argv)
    config = containerize(yaml.safe_load(args.src.read_text(encoding="utf-8")))
    args.dst.parent.mkdir(parents=True, exist_ok=True)
    args.dst.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

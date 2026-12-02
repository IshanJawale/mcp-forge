"""`simapp` command line: serve the public + admin APIs, dump snapshots."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

import uvicorn

from simapp.config import SimAppConfig
from simapp.state import SimState


def _serve(args: argparse.Namespace) -> None:
    from simapp.admin import create_admin_app
    from simapp.api.app import create_app

    cfg = SimAppConfig(seed=args.seed, version=args.version, role=args.role)
    state = SimState(cfg)
    public = uvicorn.Server(uvicorn.Config(create_app(state), host=args.host, port=args.port, log_level=args.log_level))
    # In Docker, --admin-host is an alias that only resolves on the control network, so the
    # admin API is not reachable from the agent's sandbox network.
    admin = uvicorn.Server(uvicorn.Config(create_admin_app(state), host=args.admin_host or args.host,
                                          port=args.admin_port, log_level=args.log_level))
    print(f"ShopSim {cfg.version} ({cfg.role}, seed {cfg.seed}): API :{args.port}, admin :{args.admin_port}", flush=True)

    async def main() -> None:
        await asyncio.gather(public.serve(), admin.serve())

    asyncio.run(main())


def _snapshot(args: argparse.Namespace) -> None:
    state = SimState(SimAppConfig(seed=args.seed))
    data = state.snapshot()
    out = json.dumps(data, indent=None if args.compact else 1, sort_keys=True)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(out)
        print(f"wrote {args.out}: " + ", ".join(f"{k}={len(v)}" for k, v in data.items()))
    else:
        sys.stdout.write(out)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="simapp", description="ShopSim simulated application")
    sub = parser.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the public API and the admin API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--admin-port", type=int, default=9000)
    s.add_argument("--admin-host", default=None, help="bind address for the admin API (default: --host)")
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--version", choices=["v1", "v2"], default="v1")
    s.add_argument("--role", choices=["live", "staging"], default="live")
    s.add_argument("--log-level", default="warning")
    s.set_defaults(func=_serve)

    d = sub.add_parser("snapshot", help="dump the seeded database as JSON")
    d.add_argument("--seed", type=int, default=42)
    d.add_argument("--out")
    d.add_argument("--compact", action="store_true")
    d.set_defaults(func=_snapshot)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

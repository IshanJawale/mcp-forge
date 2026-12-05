"""Run FactorySim as an independent service."""

from __future__ import annotations

import argparse

import uvicorn

from factorysim.api import create_factory_app
from factorysim.engine import FactorySimEngine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    uvicorn.run(create_factory_app(FactorySimEngine(seed=args.seed)), host=args.host, port=args.port)


if __name__ == "__main__":
    main()

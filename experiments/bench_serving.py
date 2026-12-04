"""Measure a running llama-server: loaded model, prompt / generation speed, GPU memory (TEAM.md I15).

Run on Ishan's laptop only (timing numbers come from one machine; TEAM.md "Machines"):

    uv run python -m experiments.bench_serving --url http://127.0.0.1:8080 --runs 3

Prints one JSON object. Fixed prompts, temperature 0, fixed seed, so runs are comparable.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess

import httpx

PROMPTS = [
    "List the steps to refund a cash-on-delivery order in an e-commerce API, briefly.",
    "Explain cursor pagination versus page-number pagination in two short paragraphs.",
    "Write a Python function that retries an HTTP request with an idempotency key.",
]


def gpu_memory_mib() -> int | None:
    """Total GPU memory in use, read through Docker (the GPU is only visible to containers and the host)."""
    try:
        out = subprocess.run(["docker", "run", "--rm", "--gpus", "all", "ubuntu:24.04", "nvidia-smi",
                              "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=120, check=True)
        return int(out.stdout.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def bench(url: str, runs: int, n_predict: int) -> dict:
    with httpx.Client(base_url=url, timeout=600) as client:
        props = client.get("/props").json()
        prompt_tps, gen_tps = [], []
        for _ in range(runs):
            for prompt in PROMPTS:
                t = client.post("/completion", json={"prompt": prompt, "n_predict": n_predict, "temperature": 0,
                                                     "seed": 42, "cache_prompt": False}).json()["timings"]
                prompt_tps.append(t["prompt_per_second"])
                gen_tps.append(t["predicted_per_second"])
    settings = props.get("default_generation_settings", {})
    return {
        "url": url,
        "model_path": props.get("model_path"),
        "n_ctx_per_slot": settings.get("n_ctx"),
        "slots": props.get("total_slots"),
        "requests": len(gen_tps),
        "prompt_tok_s_median": round(statistics.median(prompt_tps), 1),
        "gen_tok_s_median": round(statistics.median(gen_tps), 1),
        "gen_tok_s_min": round(min(gen_tps), 1),
        "gpu_memory_used_mib": gpu_memory_mib(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m experiments.bench_serving")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--n-predict", type=int, default=256)
    args = parser.parse_args()
    print(json.dumps(bench(args.url, args.runs, args.n_predict), indent=2))


if __name__ == "__main__":
    main()

"""The harness's models.yaml points at the LLM servers on the agent network (PLAN §17.2)."""

from agentos.env.container_models import containerize


def test_only_agent_network_models_are_kept_and_rewritten():
    config = {"models": {
        "builder-medium": {"model": "llm-builder", "base_url": "http://127.0.0.1:8080/v1"},
        "decider": {"model": "llm-decider", "base_url": "http://127.0.0.1:8081/v1"},
        "ollama-coder": {"model": "forge-coder30b:q4km-ctx8k", "base_url": "http://127.0.0.1:11434/v1"},
    }}
    out = containerize(config)["models"]
    assert out["builder-medium"]["base_url"] == "http://llm-builder:8080/v1"
    assert out["decider"]["base_url"] == "http://llm-decider:8080/v1"
    assert "ollama-coder" not in out  # a host-only Ollama tag is unreachable from the harness

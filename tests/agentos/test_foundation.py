"""Week 1 contracts exercised together with a scripted inference response."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from agentos.events import Event, EventBus, JsonlSink
from agentos.llm import FakeLLM, LLMClient, LLMError, LLMResult, ModelsConfig, ModelSettings
from agentos.schemas.actions import Phase, SearchDocs, action_schema, parse_action

ROOT = Path(__file__).resolve().parents[2]
SEARCH_REPLY = '{"type":"search_docs","query":"customer filters"}'


def test_actions_are_restricted_by_phase_and_budget():
    assert isinstance(parse_action(SEARCH_REPLY, Phase.RESEARCH), SearchDocs)
    with pytest.raises(ValidationError):
        parse_action(SEARCH_REPLY, Phase.TEST)
    give_up = '{"type":"give_up","reason":"No progress"}'
    with pytest.raises(ValidationError):
        parse_action(give_up, Phase.RESEARCH)
    assert parse_action(give_up, Phase.RESEARCH, allow_give_up=True).type == "give_up"
    assert "give_up" in action_schema(Phase.RESEARCH, allow_give_up=True)["discriminator"]["mapping"]
    assert "give_up" not in action_schema(Phase.RESEARCH)["discriminator"]["mapping"]
    assert action_schema(Phase.REGISTER)["properties"]["type"]["const"] == "register_tool"


def test_repair_spawn_is_debugger_only():
    reply = {"type": "spawn_subagents", "tasks": [{"archetype": "researcher", "scope": "docs", "brief": "Check docs"}]}
    with pytest.raises(ValidationError):
        parse_action(json.dumps(reply), Phase.REPAIR)
    reply["tasks"][0]["archetype"] = "debugger"
    assert parse_action(json.dumps(reply), Phase.REPAIR).type == "spawn_subagents"


def test_jsonl_sink_records_ordered_events(tmp_path):
    path = tmp_path / "run.jsonl"
    bus = EventBus(uuid4(), JsonlSink(path))
    started = bus.emit("session.started")
    phase = bus.emit("phase.changed", phase=Phase.BUILD, payload={"previous": "SPEC"})
    assert [Event.model_validate_json(line) for line in path.read_text().splitlines()] == [started, phase]
    assert (started.seq, phase.seq) == (1, 2)


@pytest.mark.parametrize(
    "url",
    ["https://api.example.com/v1", "http://127.0.0.1.example.com/v1", "http://user@127.0.0.1/v1",
     "http://127.0.0.1/v1?secret=value"],
)
def test_model_endpoint_rejects_unconfigured_hosts_and_credentials(url):
    with pytest.raises(ValidationError):
        ModelSettings(model="test", base_url=url, checkpoint="model.gguf", quantization="Q8_0")


def test_client_sends_schema_and_records_reply():
    schema = action_schema(Phase.RESEARCH)

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:8080/v1/chat/completions"
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_schema", "json_schema": {"name": "output", "strict": True, "schema": schema}}
        assert body["seed"] == 42
        return httpx.Response(200, json={
            "model": "llm-builder",
            "choices": [{"message": {"content": SEARCH_REPLY}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 44, "completion_tokens": 13},
        })

    events: list[Event] = []
    config = ModelsConfig.load(ROOT / "config/models.yaml")
    bus = EventBus(uuid4(), events.append)
    client = LLMClient(config, "builder-small", events=bus, transport=httpx.MockTransport(respond))
    messages = [{"role": "user", "content": "Search the docs for customer filters."}]
    result = asyncio.run(client.complete(messages, schema, phase=Phase.RESEARCH))

    assert parse_action(result.text, Phase.RESEARCH).type == "search_docs"
    assert result.prompt_tokens == 44
    assert result.completion_tokens == 13
    assert len(events) == 1
    assert events[0].type == "llm.call"
    assert events[0].phase == Phase.RESEARCH
    assert events[0].payload["text"] == SEARCH_REPLY


def test_client_logs_http_failure_and_refuses_redirect():
    requested: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://api.example.com/v1/chat/completions"})

    events: list[Event] = []
    config = ModelsConfig.load(ROOT / "config/models.yaml")
    client = LLMClient(
        config, "builder-small", events=EventBus(uuid4(), events.append), transport=httpx.MockTransport(respond)
    )
    with pytest.raises(LLMError, match="HTTP 302"):
        asyncio.run(client.complete([{"role": "user", "content": "Hello"}]))
    assert requested == ["127.0.0.1"]
    assert events[0].payload["error"] == "HTTPStatusError"


def test_fake_llm_consumes_recorded_replies_in_order():
    reply = LLMResult(text=SEARCH_REPLY, model="llm-builder")
    client = FakeLLM([reply])
    messages = [{"role": "user", "content": "Search the docs."}]
    schema = action_schema(Phase.RESEARCH)
    assert asyncio.run(client.complete(messages, schema, phase=Phase.RESEARCH)) == reply
    assert client.calls == [(messages, schema, Phase.RESEARCH)]
    with pytest.raises(LLMError, match="no scripted replies"):
        asyncio.run(client.complete(messages, schema))


@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="requires a running local llama-server")
def test_small_model_produces_valid_research_action():
    events: list[Event] = []
    config = ModelsConfig.load(ROOT / "config/models.yaml")
    client = LLMClient(config, "builder-small", events=EventBus(uuid4(), events.append))
    result = asyncio.run(client.complete(
        [{"role": "user", "content": 'Use the search_docs action to search for "customer filters".'}],
        action_schema(Phase.RESEARCH),
        phase=Phase.RESEARCH,
    ))
    assert isinstance(parse_action(result.text, Phase.RESEARCH), SearchDocs)
    assert result.completion_tokens

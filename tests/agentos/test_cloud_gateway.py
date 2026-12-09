"""Opt-in cloud provider: the gateway relay, the .env loader and the manager's provider path (no network, no Docker)."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from agentos.env import DockerEnvManager, EnvError
from agentos.env.manager import AgentRequest, AppRequest
from agentos.llm import gateway
from agentos.llm.dotenv import baseten_key, cloud_provider_status, load_dotenv
from tests.agentos.test_env_manager_docker import ENV_ID, FakeDocker, StubSim


# ---------------------------------------------------------------------- .env + status
def test_dotenv_loads_without_overriding_and_strips_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in ("A_KEY", "B_KEY", "C_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("C_KEY", "kept")
    env = tmp_path / ".env"
    env.write_text('# comment\nA_KEY="quoted value"\nexport B_KEY=plain # note\nC_KEY=ignored\n', encoding="utf-8")
    assert sorted(load_dotenv(env)) == ["A_KEY", "B_KEY"]
    assert (os.environ["A_KEY"], os.environ["B_KEY"], os.environ["C_KEY"]) == ("quoted value", "plain", "kept")
    for key in ("A_KEY", "B_KEY"):
        monkeypatch.delenv(key)


def test_missing_dotenv_is_fine(tmp_path: Path):
    assert load_dotenv(tmp_path / "nope.env") == []


def test_provider_status_never_leaks_the_key():
    off = cloud_provider_status({"BASETEN_API_KEY": ""})
    assert [p["available"] for p in off["providers"]] == [True, False]  # type: ignore[index]
    on = cloud_provider_status({"BASETEN_API_KEY": "secret-xyz", "BASETEN_MODEL": "org/model"})
    assert "secret-xyz" not in json.dumps(on)
    assert on["providers"][1] == {"id": "baseten", "label": "Baseten cloud", "available": True, "detail": "org/model"}  # type: ignore[index]
    assert baseten_key({"BASETEN_API_KEY": "your-baseten-api-key"}) is None


# ---------------------------------------------------------------------- gateway
class _Upstream(BaseHTTPRequestHandler):
    seen: list[tuple[str, dict, str]] = []
    script: list[tuple[int, dict, dict]] = []  # status, body, headers

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, body, self.headers.get("Authorization", "")))
        status, payload, headers = type(self).script.pop(0)
        data = json.dumps(payload).encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture
def relay(monkeypatch: pytest.MonkeyPatch):
    """A real gateway handler in front of a local stand-in for Baseten (the https pin is bypassed for the test)."""
    _Upstream.seen, _Upstream.script = [], []
    fake = HTTPServer(("127.0.0.1", 0), _Upstream)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    up = gateway.Upstream("test-key", "org/model", "https://inference.baseten.co/v1", 1, 0.0)
    up._url = f"http://127.0.0.1:{fake.server_port}/chat/completions"
    monkeypatch.setattr(gateway.time, "sleep", lambda s: None)
    front = HTTPServer(("127.0.0.1", 0), gateway.make_handler(up))
    threading.Thread(target=front.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{front.server_port}"
    fake.shutdown()
    front.shutdown()


def _post(base: str, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


OK = {"choices": [{"message": {"role": "assistant", "content": "{}"}}], "usage": {"completion_tokens": 3}}


def test_gateway_forwards_with_key_fixed_model_and_allowlisted_fields(relay: str):
    _Upstream.script = [(200, OK, {})]
    status, doc = _post(relay, {"model": "llm-builder", "messages": [{"role": "user", "content": "hi"}],
                                "temperature": 0.2, "repeat_penalty": 1.1, "grammar": "root ::= x"})
    assert status == 200 and doc["choices"][0]["message"]["content"] == "{}"
    path, sent, auth = _Upstream.seen[0]
    assert auth == "Api-Key test-key"
    assert sent["model"] == "org/model" and sent["temperature"] == 0.2
    assert "repeat_penalty" not in sent and "grammar" not in sent


def test_gateway_retries_rate_limits_then_succeeds(relay: str):
    _Upstream.script = [(429, {"error": {"message": "slow down"}}, {"Retry-After": "1"}),
                        (503, {"error": {"message": "busy"}}, {}), (200, OK, {})]
    status, _ = _post(relay, {"messages": [{"role": "user", "content": "hi"}]})
    assert status == 200 and len(_Upstream.seen) == 3


def test_gateway_reports_429_when_retries_run_out(relay: str):
    _Upstream.script = [(429, {"error": {"message": "limit"}}, {})] * gateway._MAX_ATTEMPTS
    status, doc = _post(relay, {"messages": [{"role": "user", "content": "hi"}]})
    assert status == 429 and "retries exhausted" in doc["error"]["message"]


def test_gateway_falls_back_when_the_model_rejects_json_schema(relay: str):
    _Upstream.script = [(400, {"error": {"message": "response_format unsupported"}}, {}), (200, OK, {})]
    status, _ = _post(relay, {"messages": [{"role": "user", "content": "act"}],
                              "response_format": {"type": "json_schema", "json_schema": {"name": "a", "schema": {"type": "object"}}}})
    assert status == 200
    retry = _Upstream.seen[1][1]
    assert "response_format" not in retry and "JSON Schema" in retry["messages"][-1]["content"]


def test_gateway_turns_null_content_into_a_string(relay: str):
    _Upstream.script = [(200, {"choices": [{"message": {"role": "assistant", "content": None}}]}, {})]
    _, doc = _post(relay, {"messages": [{"role": "user", "content": "hi"}]})
    assert doc["choices"][0]["message"]["content"] == ""


def test_structured_replies_keep_only_the_first_json_value(relay: str):
    extra = '{"type": "write_code", "slot": "a"},\n{"type": "start_tests"}'
    _Upstream.script = [(200, {"choices": [{"message": {"role": "assistant", "content": extra}}]}, {}),
                        (200, {"choices": [{"message": {"role": "assistant", "content": extra}}]}, {})]
    schema = {"type": "json_schema", "json_schema": {"name": "a", "schema": {"type": "object"}}}
    _, structured = _post(relay, {"messages": [{"role": "user", "content": "act"}], "response_format": schema})
    assert json.loads(structured["choices"][0]["message"]["content"]) == {"type": "write_code", "slot": "a"}
    _, plain = _post(relay, {"messages": [{"role": "user", "content": "chat"}]})  # free text is left alone
    assert plain["choices"][0]["message"]["content"] == extra


def test_max_tokens_gets_headroom_but_a_ceiling(relay: str):
    _Upstream.script = [(200, OK, {}), (200, OK, {})]
    _post(relay, {"messages": [{"role": "user", "content": "x"}], "max_tokens": 300})
    _post(relay, {"messages": [{"role": "user", "content": "x"}], "max_tokens": 100000})
    assert [s[1]["max_tokens"] for s in _Upstream.seen] == [300, gateway._MAX_TOKENS_CEILING]  # fixture factor is 1.0


def test_gateway_rejects_other_paths_and_bad_bodies(relay: str):
    assert _post(relay, {"no": "messages"})[0] == 400
    request = urllib.request.Request(relay + "/v1/embeddings", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(request, timeout=5)
    assert err.value.code == 404


def test_gateway_only_talks_to_baseten_over_https():
    for bad in ("http://inference.baseten.co/v1", "https://evil.example.com/v1", "https://baseten.co.evil.com/v1"):
        with pytest.raises(ValueError):
            gateway.Upstream("k", "m", bad, 1, 0.0)


# ---------------------------------------------------------------------- manager
def _manager(docker: FakeDocker, environ: dict[str, str]) -> DockerEnvManager:
    return DockerEnvManager(docker=docker, ready_timeout_s=5.0, id_factory=lambda: ENV_ID, environ=environ,
                            simenv_factory=lambda public, admin, token: StubSim())  # type: ignore[arg-type,return-value]


def test_baseten_agent_runs_a_gateway_in_place_of_the_local_llms():
    d = FakeDocker()
    environ = {"BASETEN_API_KEY": "secret-xyz", "BASETEN_MODEL": "org/model"}
    mgr = _manager(d, environ)
    asyncio.run(mgr.launch_app(AppRequest()))
    status = asyncio.run(mgr.launch_agent(ENV_ID, AgentRequest(provider="baseten")))
    assert status.state == "AGENT_READY" and status.agent and status.agent.provider == "baseten"
    start = next(c for c in d.ran("run") if f"agentos-{ENV_ID}-gateway" in c)
    assert "BASETEN_API_KEY" in start and "BASETEN_MODEL=org/model" in start
    assert "secret-xyz" not in " ".join(" ".join(c) for c in d.calls)  # the key is passed by name only
    assert "--read-only" in start and "ALL" in start and "--network" not in start  # default bridge: the only internet path
    connect = next(c for c in d.ran("network", "connect") if f"agentos-{ENV_ID}-gateway" in c)
    assert connect.count("--alias") == 2 and {"llm-builder", "llm-decider"} <= set(connect)
    assert connect[-2] == f"agentos_agent_{ENV_ID}"
    harness = next(c for c in d.ran("run") if f"agentos-{ENV_ID}-harness" in c)
    assert "secret-xyz" not in " ".join(harness) and "BASETEN" not in " ".join(harness)
    # the local llama.cpp servers are not attached in this mode
    assert not [c for c in d.ran("network", "connect") if "aip2-project-llm-builder-1" in c]


def test_local_provider_is_unchanged_and_starts_no_gateway():
    d = FakeDocker()
    mgr = _manager(d, {"BASETEN_API_KEY": "secret-xyz"})
    asyncio.run(mgr.launch_app(AppRequest()))
    asyncio.run(mgr.launch_agent(ENV_ID, AgentRequest()))
    assert not [c for c in d.ran("run") if "gateway" in " ".join(c)]
    assert [c for c in d.ran("network", "connect") if "aip2-project-llm-builder-1" in c]


def test_baseten_without_a_key_fails_before_creating_anything():
    d = FakeDocker()
    mgr = _manager(d, {"BASETEN_API_KEY": ""})
    asyncio.run(mgr.launch_app(AppRequest()))
    before = len(d.calls)
    with pytest.raises(EnvError) as err:
        asyncio.run(mgr.launch_agent(ENV_ID, AgentRequest(provider="baseten")))
    assert err.value.args and "BASETEN_API_KEY" in str(err.value)
    assert not [c for c in d.calls[before:] if c[:2] == ["network", "create"]]

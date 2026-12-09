"""Local model clients and scripted replies. Owner: Soham (TEAM.md, PLAN.md §15)."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from ipaddress import ip_address, ip_network
from pathlib import Path
from time import perf_counter
from typing import Literal, Protocol, TypedDict

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from agentos.events import EventBus
from agentos.schemas.actions import Phase


class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


class LLMResult(BaseModel):
    text: str
    model: str
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    finish_reason: str | None = None


class CompletionClient(Protocol):
    async def complete(
        self,
        messages: Sequence[Message],
        json_schema: dict | None = None,
        *,
        phase: Phase | None = None,
    ) -> LLMResult: ...


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(min_length=1)
    base_url: str
    checkpoint: str = Field(min_length=1)
    quantization: str = Field(min_length=1)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    temperature: float = Field(default=0, ge=0, le=0.3)
    seed: int = Field(default=42, ge=0)
    max_tokens: int = Field(default=1024, ge=1)
    repeat_penalty: float | None = Field(default=None, ge=1.0, le=1.5)  # llama.cpp; None: server default
    timeout_s: float = Field(default=120, gt=0, allow_inf_nan=False)

    @field_validator("base_url")
    @classmethod
    def local_endpoint(cls, value: str) -> str:
        url = httpx.URL(value)
        if (
            url.scheme not in {"http", "https"} or url.userinfo or url.query or url.fragment
            or url.path.rstrip("/") != "/v1" or not _local_host(url.host)
        ):
            raise ValueError("Use a local inference endpoint ending in /v1")
        return str(url).rstrip("/")


_PRIVATE_NETWORKS = tuple(ip_network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def _local_host(host: str) -> bool:
    if host in {"localhost", "llm-builder", "llm-decider"}:
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or any(address in network for network in _PRIVATE_NETWORKS)


class ModelsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: dict[str, ModelSettings]

    @classmethod
    def load(cls, path: Path) -> ModelsConfig:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class _Message(BaseModel):
    content: str


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _Usage(BaseModel):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)


class _Completion(BaseModel):
    model: str
    choices: list[_Choice] = Field(min_length=1)
    usage: _Usage | None = None


class LLMError(RuntimeError):
    """The configured local inference server could not complete the request."""


class LLMClient:
    """OpenAI-compatible chat client backed by an explicitly configured local endpoint."""

    def __init__(
        self,
        config: ModelsConfig,
        model_key: str,
        *,
        events: EventBus,
        agent_id: str = "lead",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = config.models[model_key]
        self._events = events
        self._agent_id = agent_id
        self._transport = transport

    def tuned(self, *, max_tokens: int | None = None, repeat_penalty: float | None = None) -> LLMClient:
        """The same endpoint and agent with per-call overrides (the builder's slot budgets, PLAN §13.3)."""
        update = {k: v for k, v in (("max_tokens", max_tokens), ("repeat_penalty", repeat_penalty)) if v is not None}
        clone = object.__new__(LLMClient)
        clone._settings = self._settings.model_copy(update=update)
        clone._events, clone._agent_id, clone._transport = self._events, self._agent_id, self._transport
        return clone

    async def complete(
        self,
        messages: Sequence[Message],
        json_schema: dict | None = None,
        *,
        phase: Phase | None = None,
    ) -> LLMResult:
        settings = self._settings
        payload = {
            "model": settings.model,
            "messages": list(messages),
            "temperature": settings.temperature,
            "seed": settings.seed,
            "max_tokens": settings.max_tokens,
        }
        if settings.repeat_penalty is not None:
            payload["repeat_penalty"] = settings.repeat_penalty
        if json_schema is not None:
            # The OpenAI shape: llama.cpp's server accepts it too, while Ollama silently ignores the
            # llama.cpp-only {"type": "json_schema", "schema": ...} shape (unconstrained output).
            payload["response_format"] = {"type": "json_schema",
                                          "json_schema": {"name": "output", "strict": True, "schema": json_schema}}

        started = perf_counter()
        try:
            transport = self._transport
            if transport is None:
                transport = httpx.AsyncHTTPTransport(retries=1, trust_env=False)
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=settings.timeout_s, transport=transport
            ) as client:
                response = await client.post(f"{settings.base_url}/chat/completions", json=payload)
                response.raise_for_status()
            completion = _Completion.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError) as exc:
            self._events.emit(
                "llm.call",
                agent_id=self._agent_id,
                phase=phase,
                payload={
                    "model": settings.model,
                    "latency_ms": round((perf_counter() - started) * 1000),
                    "error": type(exc).__name__,
                },
            )
            detail = f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
            raise LLMError(f"Local model {settings.model} failed: {detail}") from exc

        choice = completion.choices[0]
        result = LLMResult(
            text=choice.message.content,
            model=completion.model,
            prompt_tokens=completion.usage.prompt_tokens if completion.usage else None,
            completion_tokens=completion.usage.completion_tokens if completion.usage else None,
            latency_ms=round((perf_counter() - started) * 1000),
            finish_reason=choice.finish_reason,
        )
        self._events.emit("llm.call", agent_id=self._agent_id, phase=phase, payload=result.model_dump(mode="json"))
        return result


class FakeLLM:
    """Consume previously recorded replies in order and retain requests for assertions."""

    def __init__(self, replies: Iterable[LLMResult]) -> None:
        self._replies = deque(replies)
        self.calls: list[tuple[list[Message], dict | None, Phase | None]] = []

    async def complete(
        self,
        messages: Sequence[Message],
        json_schema: dict | None = None,
        *,
        phase: Phase | None = None,
    ) -> LLMResult:
        self.calls.append((list(messages), json_schema, phase))
        if not self._replies:
            raise LLMError("FakeLLM has no scripted replies left")
        return self._replies.popleft()

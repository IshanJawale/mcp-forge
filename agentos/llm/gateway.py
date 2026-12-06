"""Opt-in cloud LLM gateway: an OpenAI-compatible endpoint that forwards to Baseten Model APIs.

Why a gateway: the agent runs on an internal Docker network with no internet and must never hold a key.
This process runs in its own container, joined to that network as `llm-builder` / `llm-decider` in place of the
local llama.cpp servers. The harness, `LLMClient` and `config/models.yaml` stay unchanged. It forwards only to one
fixed HTTPS upstream, keeps the key in its environment, and never logs prompts or the key.

Standard library only, so it runs inside the existing harness image with this file mounted (no image rebuild):

    BASETEN_API_KEY=... python gateway.py --port 8080

Environment:
    BASETEN_API_KEY        required
    BASETEN_MODEL          model slug (default openai/gpt-oss-120b); the request's `model` field is ignored
    BASETEN_BASE_URL       default https://inference.baseten.co/v1 (host must end in baseten.co)
    BASETEN_MAX_CONCURRENCY  parallel upstream calls (default 2)
    BASETEN_MIN_INTERVAL_S   spacing between upstream calls (default 0.25), to stay under rate limits
    BASETEN_MAX_TOKENS_FACTOR  multiplies the caller's max_tokens (default 2.0, ceiling 8192): cloud models are wordier
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://inference.baseten.co/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
_KEEP = {"messages", "temperature", "max_tokens", "seed", "response_format", "stop", "top_p"}
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 6
_MAX_BODY = 4_000_000
_MAX_TOKENS_CEILING = 8192


class Upstream:
    """Rate-limit-aware client for one Baseten chat-completions endpoint."""

    def __init__(self, api_key: str, model: str, base_url: str, concurrency: int, min_interval_s: float,
                 max_tokens_factor: float = 1.0) -> None:
        url = urlparse(base_url)
        if url.scheme != "https" or not (url.hostname or "").endswith("baseten.co") or url.username or url.query:
            raise ValueError("BASETEN_BASE_URL must be an https baseten.co URL")
        self._key, self.model = api_key, model
        self.max_tokens_factor = max(1.0, max_tokens_factor)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._slots = threading.BoundedSemaphore(max(1, concurrency))
        self._interval = max(0.0, min_interval_s)
        self._gate = threading.Lock()
        self._next_at = 0.0

    def _pace(self) -> None:
        with self._gate:
            wait = self._next_at - time.monotonic()
            self._next_at = max(time.monotonic(), self._next_at) + self._interval
        if wait > 0:
            time.sleep(wait)

    def _post(self, payload: dict) -> tuple[int, bytes, str | None]:
        request = urllib.request.Request(  # noqa: S310  # nosec B310  # https upstream pinned in __init__
            self._url, data=json.dumps(payload).encode(), method="POST",
            headers={"Authorization": f"Api-Key {self._key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310  # nosec B310
                return response.status, response.read(), None
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Retry-After")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            return 599, json.dumps({"error": {"message": type(exc).__name__}}).encode(), None

    def chat(self, body: dict) -> tuple[int, bytes]:
        structured = "response_format" in body
        payload = {k: v for k, v in body.items() if k in _KEEP}
        payload["model"] = self.model
        payload.setdefault("temperature", 0)
        if isinstance(payload.get("max_tokens"), int):
            # The harness caps output for 4B models (256-token notes, ~1000-token slots). Large cloud models are
            # wordier (docstrings, fenced code) and would be cut off mid-statement, so give them room.
            payload["max_tokens"] = min(_MAX_TOKENS_CEILING, int(payload["max_tokens"] * self.max_tokens_factor))
        with self._slots:
            dropped_schema = False
            for attempt in range(_MAX_ATTEMPTS):
                self._pace()
                status, data, retry_after = self._post(payload)
                if status == 400 and "response_format" in payload and not dropped_schema:
                    # The model rejected server-side structured output: ask for it in words instead.
                    schema = json.dumps(payload["response_format"].get("json_schema", {}).get("schema", {}))
                    payload = {**{k: v for k, v in payload.items() if k != "response_format"},
                               "messages": [*payload["messages"],
                                            {"role": "user", "content": f"Reply with only one JSON object that matches this JSON Schema, no prose: {schema}"}]}
                    dropped_schema = True
                    continue
                if status in _RETRY_STATUS or status == 599:
                    try:
                        delay = float(retry_after) if retry_after else 0.0
                    except ValueError:
                        delay = 0.0
                    time.sleep(min(30.0, max(delay, 1.5 * (2 ** attempt))))
                    continue
                return status, self._normalise(status, data, structured)
            return 429, json.dumps({"error": {"message": "upstream rate limit: retries exhausted"}}).encode()

    @staticmethod
    def _normalise(status: int, data: bytes, structured: bool = False) -> bytes:
        """Keep what LLMClient validates: string content (reasoning models may return null) and a model name.

        A grammar-constrained local model stops after one JSON value; a cloud model may append a second action
        (two JSON objects back to back). With structured output requested, keep only the first JSON value."""
        if status != 200:
            return data
        try:
            doc = json.loads(data)
            for choice in doc.get("choices", []):
                message = choice.get("message") or {}
                if message.get("content") is None:
                    message["content"] = ""
                if structured:
                    message["content"] = _first_json_value(message["content"])
                choice["message"] = message
            return json.dumps(doc).encode()
        except ValueError:
            return data


def _first_json_value(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return text
    try:
        _, end = json.JSONDecoder().raw_decode(text, start)
    except ValueError:
        return text
    return text[start:end]


def make_handler(upstream: Upstream) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "forge-gateway"

        def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in {"/health", "/v1/health"}:
                self._send(200, json.dumps({"status": "ok", "provider": "baseten", "model": upstream.model}).encode())
            elif self.path == "/v1/models":
                self._send(200, json.dumps({"data": [{"id": upstream.model, "object": "model"}]}).encode())
            else:
                self._send(404, b'{"error":{"message":"not found"}}')

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/chat/completions":
                return self._send(404, b'{"error":{"message":"only /v1/chat/completions"}}')
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > _MAX_BODY:
                return self._send(413, b'{"error":{"message":"bad body size"}}')
            try:
                body = json.loads(self.rfile.read(length))
                if not isinstance(body.get("messages"), list):
                    raise ValueError
            except ValueError:
                return self._send(400, b'{"error":{"message":"expected an OpenAI chat request"}}')
            status, data = upstream.chat(body)
            self._send(status, data)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002  # never log request details
            return

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="0.0.0.0")  # nosec B104  # inside its own container, on internal + bridge networks only
    parser.add_argument("--list-models", action="store_true", help="print the model slugs your key can use, then exit")
    args = parser.parse_args(argv)
    key = os.environ.get("BASETEN_API_KEY", "").strip()
    if not key:
        print("BASETEN_API_KEY is not set", file=sys.stderr)
        return 2
    if args.list_models:
        base = (os.environ.get("BASETEN_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        Upstream(key, DEFAULT_MODEL, base, 1, 0)  # validates the host
        request = urllib.request.Request(base + "/models", headers={"Authorization": f"Api-Key {key}"})  # noqa: S310  # nosec B310  # https baseten.co, validated above
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310  # nosec B310
            for item in json.loads(response.read()).get("data", []):
                print(item.get("id"))
        return 0
    upstream = Upstream(
        key, os.environ.get("BASETEN_MODEL") or DEFAULT_MODEL, os.environ.get("BASETEN_BASE_URL") or DEFAULT_BASE_URL,
        int(os.environ.get("BASETEN_MAX_CONCURRENCY", "2")), float(os.environ.get("BASETEN_MIN_INTERVAL_S", "0.25")),
        float(os.environ.get("BASETEN_MAX_TOKENS_FACTOR", "2.0")),
    )
    print(f"forge-gateway: {upstream.model} via {upstream._url.rsplit('/chat', 1)[0]} on :{args.port}", flush=True)
    ThreadingHTTPServer((args.host, args.port), make_handler(upstream)).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

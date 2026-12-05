"""Integration tests for FORGE Factory Control API, RAG, tool generation, and SSE streams."""

import json
import time

from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.env.fake_manager import FakeEnvManager


def _wait_chat(client: TestClient, session_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/factory/chat/{session_id}").json()
        if data["status"] != "RUNNING":
            return data
        time.sleep(0.05)
    raise AssertionError("Chat session did not finish in time")


def test_factory_chat_diagnosis_and_recovery_end_to_end(tmp_path):
    async def noop_run(*_args):
        raise AssertionError("Unused")

    app = create_app(FakeEnvManager(), noop_run, data_dir=tmp_path)
    # Use an unreachable LLM port so test is fast, offline, and verifies deterministic-preview honesty
    app.state.factory_hub.llm_base_url = "http://127.0.0.1:19999/v1"

    with TestClient(app) as client:
        # 1. Inject overheating failure on M2-REFLOW-A and advance ticks
        fail = client.post("/v1/factory/machines/M2-REFLOW-A/fail", json={"mode": "overheat"})
        assert fail.status_code == 200
        client.post("/v1/factory/sim/tick", json={"steps": 14})

        # 2. Ask what is happening
        diag = client.post("/factory/chat", json={"message": "What's happening in the factory?"})
        assert diag.status_code == 202
        diag_res = _wait_chat(client, diag.json()["session_id"])
        assert diag_res["status"] == "COMPLETED"
        assert diag_res["execution_mode"] == "deterministic-preview"
        assert "M2-REFLOW-A" in diag_res["reply"]
        assert len(diag_res["retrieved_docs"]) > 0

        # 3. Ask FORGE to recover production without exceeding capacity or quality
        rec = client.post(
            "/factory/chat",
            json={"message": "Recover production without exceeding machine capacity or compromising product quality."},
        )
        assert rec.status_code == 202
        sid = rec.json()["session_id"]
        rec_res = _wait_chat(client, sid)
        assert rec_res["status"] == "COMPLETED"
        assert rec_res["verdict"]["success"] is True
        assert rec_res["generated_tool"]["name"] == "execute_safe_line_recovery"
        assert rec_res["generated_tool"]["static_ok"] is True

        # 4. Verify SSE stream returns real structured events
        sse = client.get(f"/factory/chat/{sid}/events")
        events = [json.loads(line[6:]) for line in sse.text.splitlines() if line.startswith("data: ")]
        types = [e["type"] for e in events if "type" in e]
        for expected in ("api.probe", "docs.retrieved", "tool.spec_written", "tool.code_written", "tool.static_check", "tool.test_run", "tool.registered", "tool.called", "verifier.result"):
            assert expected in types

        # 5. Verify live state keeps M2 offline and factory RECOVERED
        state = client.get("/v1/factory/state").json()
        m2 = next(m for m in state["machines"] if m["id"] == "M2-REFLOW-A")
        assert m2["status"] == "FAILED"
        assert state["metrics"]["capacity_violations"] == 0
        assert state["metrics"]["qc_pass_rate_pct"] >= 95.0
        assert state["metrics"]["factory_status"] == "RECOVERED"

        # 6. Verify registry lists the generated tool
        tools = client.get("/factory/tools").json()
        assert len(tools["builtin"]) == 4
        assert tools["generated"][0]["name"] == "execute_safe_line_recovery"
        assert tools["generated"][0]["revisions"][0]["lifecycle"] == "REGISTERED"

        # 7. Verify reset restores normal plant & clears generated tools
        reset = client.post("/factory/reset", json={"seed": 42, "clear_generated_tools": True}).json()
        assert reset["metrics"]["failed_machines"] == 0
        assert client.get("/factory/tools").json()["generated"] == []

"""S9 decision schemas, fallback, and reproducible traces."""

import asyncio
import json
from uuid import uuid4

import pytest

from agentos.controller import BudgetLeft, Controller, ControllerState, LLMDecider
from agentos.events import EventBus
from agentos.llm import LLMError, LLMResult
from agentos.schemas.actions import Phase


def state(**updates):
    return ControllerState(
        phase=Phase.TEST, steps_used=15, budget_left=BudgetLeft(steps=45, generated_tokens=999, probes=12),
        **updates,
    )


def test_controller_state_is_bounded_and_keeps_last_observations():
    data = state(
        last_observations=('! "bad" \\' * 50, "é漢" * 100, "No matching rows" * 50),
        error_categories=("invalid_action", "api_mismatch", "rate_limit"),
        objective_level_guess="L4", repair_count=4, test_pass_ratio=1 / 3,
    )
    assert len(data.model_dump_json().encode()) <= 512
    assert len(data.last_observations) == 3
    assert data.last_observations[1].startswith("é漢")
    assert ControllerState.model_validate_json(data.model_dump_json()) == data


class Model:
    def __init__(self, reply):
        self.reply = reply

    async def complete(self, messages, schema, *, phase):
        assert phase == Phase.TEST
        assert schema["properties"]["decision"]["enum"] == ["repair", "re_research"]
        assert json.loads(messages[-1]["content"].split("STATE: ", 1)[1])["steps_used"] == 15
        if self.reply is None:
            raise LLMError("no model")
        return LLMResult(text=self.reply, model="decider")


@pytest.mark.parametrize(("response", "expected", "source", "fallback"), [
    ('{"decision":"re_research","confidence":0.9,"reason":"Read the docs"}', "re_research", "decider", None),
    ('{"decision":"re_research","confidence":0.2,"reason":"Read the docs"}', "repair", "rules", "low_confidence"),
    ('{"decision":"respec","confidence":0.9,"reason":"Change the spec"}', "repair", "rules", "unavailable_choice"),
    ('{"decision":"repair","confidence":"high","reason":"Patch"}', "repair", "rules", "invalid_response"),
    (None, "repair", "rules", "model_error"),
])
def test_decision_selection_and_fallback_are_logged(response, expected, source, fallback):
    events = []
    snapshot = state(error_categories=("assertion",))
    controller = Controller(EventBus(uuid4(), events.append), LLMDecider(Model(response)))
    decision = asyncio.run(controller.choose(snapshot, "D3", ("repair", "re_research")))
    assert decision.decision == expected
    payload = events[0].payload
    assert payload["decision_id"] == "D3"
    assert payload["state"] == snapshot.model_dump(mode="json")
    assert payload["options"] == ["repair", "re_research"]
    assert payload["choice"] == expected
    assert payload["source"] == source
    assert payload.get("fallback") == fallback


def test_rule_researches_mismatch_and_logs_legal_transition():
    events = []
    snapshot = state(error_categories=("api_mismatch",))
    controller = Controller(EventBus(uuid4(), events.append))
    assert asyncio.run(controller.choose(snapshot, "D3", ["repair", "re_research"])).decision == "re_research"
    controller.transition(snapshot, Phase.REPAIR, "The staging test failed")
    transition = events[-1].payload
    assert transition["decision"] == "D2"
    assert transition["options"] == ["REPAIR"]
    assert transition["previous"] == "TEST"
    assert transition["next"] == "REPAIR"
    with pytest.raises(ValueError, match="Invalid options"):
        asyncio.run(controller.choose(snapshot, "D3", ["give_up"]))

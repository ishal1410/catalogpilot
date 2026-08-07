"""The answer/save loop, exercised against a fake runner — no network, no model.

These tests pin the behaviour that matters for a live demo: tool calls are
captured as evidence, failures degrade to messages instead of stack traces,
rate limits are named for what they are, and a write-back is only reported as
successful when the write tool was genuinely called.
"""

from __future__ import annotations

import pytest

from catalogpilot.agent import (
    MAX_TOOL_CALLS,
    SAVE_TOOL_NAME,
    CatalogPilot,
    CatalogPilotError,
    RateLimitedError,
    WriteBackError,
    new_insight_title,
)


class FakePart:
    def __init__(self, text=None, function_call=None):
        self.text = text
        self.function_call = function_call
        self.function_response = None


class FakeCall:
    def __init__(self, name, args=None):
        self.name = name
        self.args = args or {}


class FakeContent:
    def __init__(self, parts):
        self.parts = parts


class FakeEvent:
    def __init__(self, parts, final=False):
        self.content = FakeContent(parts)
        self._final = final

    def is_final_response(self):
        return self._final


class FakeRunner:
    """Replays a scripted event stream, recording the messages it was sent."""

    def __init__(self, events=None, error=None):
        self._events = events or []
        self._error = error
        self.sent: list[str] = []

    def run_async(self, *, user_id, session_id, new_message):
        self.sent.append(new_message)
        events, error = self._events, self._error

        async def stream():
            if error is not None:
                raise error
            for event in events:
                yield event

        return stream()


@pytest.fixture(autouse=True)
def plain_text_messages(monkeypatch):
    """Skip the google.genai Content wrapper so tests need no SDK installed."""
    monkeypatch.setattr("catalogpilot.agent._user_message", lambda text: text)


def make_pilot(events=None, error=None):
    runner = FakeRunner(events=events, error=error)
    return CatalogPilot(runner, "session-1"), runner


@pytest.mark.asyncio
async def test_answer_returns_final_text():
    pilot, _ = make_pilot([FakeEvent([FakePart(text="Orders is fed by 3 tables.")], final=True)])

    result = await pilot.answer("what feeds orders?")

    assert result.text == "Orders is fed by 3 tables."


@pytest.mark.asyncio
async def test_answer_captures_tool_calls_as_evidence():
    pilot, _ = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall("search", {"query": "orders"}))]),
            FakeEvent([FakePart(function_call=FakeCall("get_lineage", {"urn": "urn:li:x"}))]),
            FakeEvent([FakePart(text="Answer.")], final=True),
        ]
    )

    result = await pilot.answer("what feeds orders?")

    assert [call.name for call in result.tool_calls] == ["search", "get_lineage"]
    assert result.tool_calls[0].args == {"query": "orders"}
    assert result.called("get_lineage")


@pytest.mark.asyncio
async def test_tool_calls_are_capped():
    events = [
        FakeEvent([FakePart(function_call=FakeCall(f"tool_{i}"))])
        for i in range(MAX_TOOL_CALLS + 5)
    ]
    events.append(FakeEvent([FakePart(text="Done.")], final=True))
    pilot, _ = make_pilot(events)

    result = await pilot.answer("q")

    assert len(result.tool_calls) == MAX_TOOL_CALLS


@pytest.mark.asyncio
async def test_empty_answer_becomes_a_usable_message():
    pilot, _ = make_pilot([FakeEvent([FakePart(text="")], final=True)])

    result = await pilot.answer("q")

    assert "could not produce an answer" in result.text


@pytest.mark.asyncio
async def test_rate_limit_is_named_not_leaked():
    pilot, _ = make_pilot(error=RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded"))

    with pytest.raises(RateLimitedError) as excinfo:
        await pilot.answer("q")

    assert "rate limited" in str(excinfo.value).lower()


@pytest.mark.asyncio
async def test_other_failures_do_not_escape_raw():
    pilot, _ = make_pilot(error=ConnectionError("connection refused"))

    with pytest.raises(CatalogPilotError) as excinfo:
        await pilot.answer("q")

    assert not isinstance(excinfo.value, RateLimitedError)
    assert "connection refused" in str(excinfo.value)


@pytest.mark.asyncio
async def test_save_insight_succeeds_when_write_tool_was_called():
    pilot, runner = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)
    assert "title: T" in runner.sent[0]


@pytest.mark.asyncio
async def test_save_insight_fails_when_model_only_claims_to_have_saved():
    """A model saying 'saved!' without calling the tool must not count."""
    pilot, _ = make_pilot([FakeEvent([FakePart(text="Saved it for you!")], final=True)])

    with pytest.raises(WriteBackError) as excinfo:
        await pilot.save_insight("T", "body")

    assert SAVE_TOOL_NAME in str(excinfo.value)


@pytest.mark.asyncio
async def test_save_insight_requires_a_title():
    pilot, _ = make_pilot()

    with pytest.raises(WriteBackError, match="title"):
        await pilot.save_insight("   ", "body")


def test_insight_title_is_derived_from_the_question():
    assert new_insight_title("Which tables feed orders?") == "CatalogPilot: Which tables feed orders"


def test_insight_title_survives_an_empty_question():
    assert new_insight_title("   ").startswith("CatalogPilot insight ")

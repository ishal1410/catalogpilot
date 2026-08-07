"""The answer/save loop, exercised against a fake runner — no network, no model.

These tests pin the behaviour that matters for a live demo: tool calls are
captured as evidence, failures degrade to messages instead of stack traces,
rate limits are named for what they are, and a write-back is only reported as
successful when the write tool was genuinely called.
"""

from __future__ import annotations

import pytest

from catalogpilot.agent import (
    ALLOWED_MUTATION_TOOLS,
    MAX_LLM_CALLS,
    SAVE_TOOL_NAME,
    CatalogPilot,
    CatalogPilotError,
    RateLimitedError,
    WriteBackError,
    new_insight_title,
    select_tools,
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
        self.run_configs: list = []

    def run_async(self, *, user_id, session_id, new_message, run_config=None):
        self.sent.append(new_message)
        self.run_configs.append(run_config)
        events, error = self._events, self._error

        async def stream():
            if error is not None:
                raise error
            for event in events:
                yield event

        return stream()


@pytest.fixture(autouse=True)
def plain_text_messages(monkeypatch):
    """Skip the google.genai / ADK wrappers so tests need no SDK installed."""
    monkeypatch.setattr("catalogpilot.agent._user_message", lambda text: text)
    monkeypatch.setattr(
        "catalogpilot.agent._run_config", lambda: f"run_config(max_llm_calls={MAX_LLM_CALLS})"
    )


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
async def test_every_run_is_bounded_by_run_config():
    """The bound must reach the runner — recording fewer calls is not a bound."""
    pilot, runner = make_pilot([FakeEvent([FakePart(text="Done.")], final=True)])

    await pilot.answer("q")

    assert runner.run_configs == [f"run_config(max_llm_calls={MAX_LLM_CALLS})"]


def test_call_bound_is_far_below_the_adk_default():
    """ADK defaults max_llm_calls to 500, enough to burn a free-tier quota."""
    assert 0 < MAX_LLM_CALLS <= 20


@pytest.mark.asyncio
async def test_all_tool_calls_are_recorded_as_evidence():
    """Evidence must be complete; the loop is bounded by run_config, not by truncation."""
    events = [
        FakeEvent([FakePart(function_call=FakeCall(f"tool_{i}"))]) for i in range(12)
    ]
    events.append(FakeEvent([FakePart(text="Done.")], final=True))
    pilot, _ = make_pilot(events)

    result = await pilot.answer("q")

    assert len(result.tool_calls) == 12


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
async def test_unrelated_error_mentioning_a_quota_is_not_a_rate_limit():
    """A bare 'quota' substring must not mislabel an unrelated failure."""
    pilot, _ = make_pilot(error=RuntimeError("disk quota check failed for /var"))

    with pytest.raises(CatalogPilotError) as excinfo:
        await pilot.answer("q")

    assert not isinstance(excinfo.value, RateLimitedError)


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


def _named(*names):
    """Stand-ins for the Agent Context Kit's tool callables, which carry __name__."""

    def make(name):
        def tool():  # pragma: no cover - never invoked, only inspected
            ...

        tool.__name__ = name
        return tool

    return [make(name) for name in names]


def test_destructive_mutations_are_not_exposed_to_the_model():
    read = _named("search", "get_lineage")
    every = _named(
        "search",
        "get_lineage",
        "save_document",
        "remove_owners",
        "remove_tags",
        "update_description",
    )

    kept = {tool.__name__ for tool in select_tools(read, every)}

    assert kept == {"search", "get_lineage", "save_document"}
    assert "remove_owners" not in kept
    assert "update_description" not in kept


def test_unknown_future_mutation_is_excluded_by_default():
    """A new destructive tool in a later kit release must not be granted silently."""
    read = _named("search")
    every = _named("search", "save_document", "purge_everything")

    kept = {tool.__name__ for tool in select_tools(read, every)}

    assert "purge_everything" not in kept


def test_write_back_tool_is_the_only_allowed_mutation():
    assert ALLOWED_MUTATION_TOOLS == {SAVE_TOOL_NAME}


def test_insight_title_is_derived_from_the_question():
    assert new_insight_title("Which tables feed orders?") == "CatalogPilot: Which tables feed orders"


def test_insight_title_survives_an_empty_question():
    assert new_insight_title("   ").startswith("CatalogPilot insight ")

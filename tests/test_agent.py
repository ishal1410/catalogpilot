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
    DEFAULT_RETRY_DELAY_SECONDS,
    MAX_LLM_CALLS,
    MAX_QUESTION_CHARS,
    MAX_RATE_LIMIT_RETRIES,
    OFF_TOPIC_REPLY,
    SAVE_INSTRUCTION,
    SAVE_TOOL_NAME,
    CallLedger,
    CatalogPilot,
    CatalogPilotError,
    RateLimitedError,
    WriteBackError,
    about_app_reply,
    check_question,
    classify_with_gemini,
    greeting_reply,
    new_insight_title,
    select_tools,
)
from catalogpilot.config import Config


class FakePart:
    def __init__(self, text=None, function_call=None, function_response=None):
        self.text = text
        self.function_call = function_call
        self.function_response = function_response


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
    """Replays a scripted event stream, recording the messages it was sent.

    `error` raises on every run. `errors_then_events` raises the given errors on
    the first runs and only then replays the events, which is what a throttled
    request that eventually succeeds looks like.
    """

    def __init__(
        self,
        events=None,
        error=None,
        errors_then_events=None,
        error_after_events=None,
    ):
        self._events = events or []
        self._error = error
        self._pending_errors = list(errors_then_events or [])
        # A throttle that lands mid-stream, after events have already been
        # yielded — and, because ADK persists each event before yielding it,
        # after any tool those events describe has already run for real.
        self._error_after_events = error_after_events
        self.sent: list[str] = []
        self.run_configs: list = []
        self.run_count = 0

    def run_async(self, *, user_id, session_id, new_message, run_config=None):
        self.sent.append(new_message)
        self.run_configs.append(run_config)
        self.run_count += 1
        events, error = self._events, self._error
        mid_stream = self._error_after_events
        pending = self._pending_errors.pop(0) if self._pending_errors else None

        async def stream():
            if pending is not None:
                raise pending
            if error is not None:
                raise error
            for event in events:
                yield event
            if mid_stream is not None:
                raise mid_stream

        return stream()


@pytest.fixture(autouse=True)
def plain_text_messages(monkeypatch):
    """Skip the google.genai / ADK wrappers so tests need no SDK installed."""
    monkeypatch.setattr("catalogpilot.agent._user_message", lambda text: text)
    monkeypatch.setattr(
        "catalogpilot.agent._run_config", lambda: f"run_config(max_llm_calls={MAX_LLM_CALLS})"
    )


def make_pilot(events=None, error=None, errors_then_events=None, error_after_events=None):
    """Build a pilot whose retry waits are recorded rather than actually slept.

    Without this the rate-limit tests would spend the full backoff window
    sleeping, and the recorded delays would go unchecked.
    """
    runner = FakeRunner(
        events=events,
        error=error,
        errors_then_events=errors_then_events,
        error_after_events=error_after_events,
    )
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    pilot = CatalogPilot(runner, "session-1", sleep=fake_sleep)
    pilot.slept = slept  # type: ignore[attr-defined]
    return pilot, runner


def grounded(*events):
    """A realistic event stream: the agent looks something up, then answers.

    Answers carry a tool call because an answer without one is not evidence
    backed and `answer()` refuses to present it.
    """
    return [FakeEvent([FakePart(function_call=FakeCall("search", {"query": "orders"}))]), *events]


@pytest.mark.asyncio
async def test_answer_returns_final_text():
    pilot, _ = make_pilot(
        grounded(FakeEvent([FakePart(text="Orders is fed by 3 tables.")], final=True))
    )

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
    pilot, runner = make_pilot(grounded(FakeEvent([FakePart(text="Done.")], final=True)))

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
    pilot, _ = make_pilot(grounded(FakeEvent([FakePart(text="")], final=True)))

    result = await pilot.answer("q")

    assert "could not produce an answer" in result.text


@pytest.mark.asyncio
async def test_rate_limit_is_named_not_leaked():
    pilot, _ = make_pilot(error=RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded"))

    with pytest.raises(RateLimitedError) as excinfo:
        await pilot.answer("q")

    assert "rate limited" in str(excinfo.value).lower()


@pytest.mark.asyncio
async def test_rate_limit_is_retried_before_being_reported():
    """The free tier's binding limit is per minute, so a 429 is worth waiting out."""
    throttle = RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
    pilot, runner = make_pilot(
        grounded(FakeEvent([FakePart(text="Orders is fed by 3 tables.")], final=True)),
        errors_then_events=[throttle, throttle],
    )

    result = await pilot.answer("what feeds orders?")

    assert result.text == "Orders is fed by 3 tables."
    assert runner.run_count == 3, "should have retried twice before succeeding"
    assert len(pilot.slept) == 2


@pytest.mark.asyncio
async def test_rate_limit_gives_up_after_a_bounded_number_of_retries():
    """Retrying forever would hang the UI on a genuinely exhausted daily quota."""
    pilot, runner = make_pilot(error=RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded"))

    with pytest.raises(RateLimitedError):
        await pilot.answer("q")

    assert runner.run_count == MAX_RATE_LIMIT_RETRIES + 1
    assert len(pilot.slept) == MAX_RATE_LIMIT_RETRIES


@pytest.mark.asyncio
async def test_retry_waits_the_delay_the_api_asked_for():
    """Gemini reports how long to wait; ignoring it just burns another retry."""
    pilot, _ = make_pilot(
        error=RuntimeError(
            "429 RESOURCE_EXHAUSTED ... 'retryDelay': '21s'. Please retry in 21.884817437s"
        )
    )

    with pytest.raises(RateLimitedError):
        await pilot.answer("q")

    assert pilot.slept[0] == pytest.approx(22.0), "21s plus a second of headroom"


@pytest.mark.asyncio
async def test_retry_falls_back_to_a_default_delay_when_none_is_given():
    pilot, _ = make_pilot(error=RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded"))

    with pytest.raises(RateLimitedError):
        await pilot.answer("q")

    assert pilot.slept[0] == DEFAULT_RETRY_DELAY_SECONDS


@pytest.mark.asyncio
async def test_a_non_rate_limit_error_is_not_retried():
    """Retrying a connection failure just delays the message the user needs."""
    pilot, runner = make_pilot(error=ConnectionError("connection refused"))

    with pytest.raises(CatalogPilotError):
        await pilot.answer("q")

    assert runner.run_count == 1
    assert pilot.slept == []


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
async def test_saving_goes_to_the_save_runner_when_there_is_one():
    """Saving needs one tool and no workflows, so it does not pay for them.

    The chat runner carries five DataHub Skills — 83k characters re-read before
    the model may call anything — which made a one-call save take 61 seconds
    against the live instance. The save runner carries a paragraph.
    """
    chat = FakeRunner(events=[FakeEvent([FakePart(text="chat")], final=True)])
    saver = FakeRunner(
        events=[
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )
    pilot = CatalogPilot(chat, "chat-session", save_runner=saver, save_session_id="save-session")

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)
    assert "title: T" in saver.sent[0]
    assert chat.sent == []


@pytest.mark.asyncio
async def test_saving_falls_back_to_the_chat_runner_when_there_is_no_save_runner():
    """One argument away from the old behaviour, so a broken save runner is survivable."""
    pilot, runner = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)
    assert "title: T" in runner.sent[0]


def test_the_save_instruction_does_not_carry_the_skill_workflows():
    assert "save_document" in SAVE_INSTRUCTION
    assert len(SAVE_INSTRUCTION) < 600
    for workflow in ("datahub-search", "datahub-lineage", "datahub-enrich"):
        assert workflow not in SAVE_INSTRUCTION


@pytest.mark.asyncio
async def test_save_insight_fails_when_model_only_claims_to_have_saved():
    """A model saying 'saved!' without calling the tool must not count."""
    pilot, _ = make_pilot([FakeEvent([FakePart(text="Saved it for you!")], final=True)])

    with pytest.raises(WriteBackError) as excinfo:
        await pilot.save_insight("T", "body")

    assert SAVE_TOOL_NAME in str(excinfo.value)


class FakeResponse:
    """A tool result as ADK delivers it: `part.function_response.response`."""

    def __init__(self, name, response):
        self.name = name
        self.response = response


def responded(name, response):
    """The response event ADK yields after a tool runs."""
    return FakeEvent([FakePart(function_response=FakeResponse(name, response))])


@pytest.mark.asyncio
async def test_save_insight_fails_when_the_write_tool_reports_failure():
    """save_document reports a failed write by returning success=False, not by raising.

    Its own body wraps the upsert in `except Exception` and returns
    {"success": False}, so DataHub being down or the token lacking write
    permission both come back as an ordinary result. Trusting the call alone
    tells the user their answer was saved when nothing was written.
    """
    pilot, _ = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            responded(
                SAVE_TOOL_NAME,
                {"success": False, "urn": None, "message": "Error saving document: 500"},
            ),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    with pytest.raises(WriteBackError):
        await pilot.save_insight("T", "body")


@pytest.mark.asyncio
async def test_save_insight_surfaces_the_reason_the_write_failed():
    pilot, _ = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            responded(
                SAVE_TOOL_NAME,
                {"success": False, "urn": None, "message": "title cannot be empty"},
            ),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    with pytest.raises(WriteBackError, match="title cannot be empty"):
        await pilot.save_insight("T", "body")


@pytest.mark.asyncio
async def test_save_insight_succeeds_when_the_write_tool_reports_success():
    pilot, _ = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            responded(
                SAVE_TOOL_NAME,
                {"success": True, "urn": "urn:li:document:abc", "message": "Successfully created"},
            ),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)


@pytest.mark.asyncio
async def test_save_insight_still_accepts_a_call_with_no_result_event():
    """Not every runner surfaces tool results; absence must not fail a real save."""
    pilot, _ = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)


def throttled():
    return RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")


def saved_then_throttled():
    """The write lands, then the turn is throttled before the model can confirm.

    ADK appends each event to the session before yielding it, so by the time the
    429 surfaces the document really has been written to DataHub.
    """
    return [
        FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
        responded(
            SAVE_TOOL_NAME,
            {"success": True, "urn": "urn:li:document:abc", "message": "Successfully created"},
        ),
    ]


@pytest.mark.asyncio
async def test_a_write_that_already_succeeded_is_not_sent_again():
    """Resending the save instruction after a confirmed write duplicates the document."""
    pilot, runner = make_pilot(
        events=saved_then_throttled(), error_after_events=throttled()
    )

    await pilot.save_insight("T", "body")

    assert runner.run_count == 1, "the write already landed; it must not be reissued"


@pytest.mark.asyncio
async def test_a_write_that_already_succeeded_is_not_reported_as_a_failure():
    """Telling the user 'not saved' when the document exists is the bug we just fixed, inverted."""
    pilot, _ = make_pilot(events=saved_then_throttled(), error_after_events=throttled())

    result = await pilot.save_insight("T", "body")

    assert result.called(SAVE_TOOL_NAME)
    assert result.result_for(SAVE_TOOL_NAME).response["success"] is True


@pytest.mark.asyncio
async def test_a_throttle_with_no_write_behind_it_still_retries_and_reports():
    """The new short-circuit must not swallow a genuine rate limit."""
    pilot, runner = make_pilot(error=throttled())

    with pytest.raises(RateLimitedError):
        await pilot.save_insight("T", "body")

    assert runner.run_count == MAX_RATE_LIMIT_RETRIES + 1


@pytest.mark.asyncio
async def test_a_failed_write_behind_a_throttle_is_still_a_failure():
    """A save_document that returned success=False is not a reason to stop retrying."""
    events = [
        FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
        responded(SAVE_TOOL_NAME, {"success": False, "urn": None, "message": "nope"}),
    ]
    pilot, _ = make_pilot(events=events, error_after_events=throttled())

    with pytest.raises((RateLimitedError, WriteBackError)):
        await pilot.save_insight("T", "body")


@pytest.mark.asyncio
async def test_save_insight_requires_a_title():
    pilot, _ = make_pilot()

    with pytest.raises(WriteBackError, match="title"):
        await pilot.save_insight("   ", "body")


class TestLiveProgress:
    """Fourteen seconds of blank spinner reads as broken; the work is visible."""

    @pytest.mark.asyncio
    async def test_each_catalog_call_is_reported_while_it_happens(self):
        seen = []
        pilot, _ = make_pilot(
            [
                FakeEvent([FakePart(function_call=FakeCall("search", {"query": "orders"}))]),
                FakeEvent([FakePart(function_call=FakeCall("get_lineage", {"urn": "x"}))]),
                FakeEvent([FakePart(text="Answer.")], final=True),
            ]
        )

        await pilot.answer("what feeds orders?", on_progress=seen.append)

        assert "search" in seen
        assert "get_lineage" in seen

    @pytest.mark.asyncio
    async def test_progress_arrives_before_the_answer_returns(self):
        """Reporting them all at the end would be no better than the spinner."""
        order = []
        pilot, _ = make_pilot(
            [
                FakeEvent([FakePart(function_call=FakeCall("search", {"query": "o"}))]),
                FakeEvent([FakePart(text="Answer.")], final=True),
            ]
        )

        def note(name):
            order.append(("progress", name))

        result = await pilot.answer("q", on_progress=note)
        order.append(("returned", result.text))

        assert order[0] == ("progress", "search")
        assert order[-1] == ("returned", "Answer.")

    @pytest.mark.asyncio
    async def test_a_broken_progress_callback_does_not_break_the_answer(self):
        def explode(name):
            raise RuntimeError("UI blew up")

        pilot, _ = make_pilot(
            grounded(FakeEvent([FakePart(text="Answer.")], final=True))
        )

        result = await pilot.answer("q", on_progress=explode)

        assert result.text == "Answer."

    @pytest.mark.asyncio
    async def test_answering_without_a_callback_still_works(self):
        pilot, _ = make_pilot(grounded(FakeEvent([FakePart(text="Answer.")], final=True)))

        assert (await pilot.answer("q")).text == "Answer."


class TestRepeatedCalls:
    """The model repeats itself on vague questions, and repeats cost tokens.

    Asked "whats new", it issued search_documents(query="*") three times in one
    turn. Each repeat re-enters the conversation and is resent on every later
    turn, and it reads as flailing in the evidence panel.
    """

    def test_the_first_call_runs_normally(self):
        ledger = CallLedger()
        calls = []

        def search(**kw):
            calls.append(kw)
            return {"total": 3}

        guarded = ledger.guard(search)
        assert guarded(query="orders") == {"total": 3}
        assert len(calls) == 1

    def test_an_identical_repeat_is_refused_without_hitting_datahub(self):
        ledger = CallLedger()
        calls = []

        def search(**kw):
            calls.append(kw)
            return {"total": 3}

        guarded = ledger.guard(search)
        guarded(query="orders")
        again = guarded(query="orders")

        assert len(calls) == 1, "the catalog must not be asked the same thing twice"
        assert "already" in str(again).lower()

    def test_different_arguments_still_run(self):
        ledger = CallLedger()
        calls = []

        def search(**kw):
            calls.append(kw)
            return {"total": 1}

        guarded = ledger.guard(search)
        guarded(query="orders")
        guarded(query="customers")
        assert len(calls) == 2

    def test_a_new_question_starts_a_fresh_ledger(self):
        ledger = CallLedger()
        calls = []

        def search(**kw):
            calls.append(kw)
            return {"total": 1}

        guarded = ledger.guard(search)
        guarded(query="orders")
        ledger.reset()
        guarded(query="orders")
        assert len(calls) == 2, "asking again later is legitimate"

    def test_the_wrapper_keeps_the_adk_schema(self):
        ledger = CallLedger()

        def get_lineage(urn: str):
            """Trace lineage."""
            return {}

        guarded = ledger.guard(get_lineage)
        assert guarded.__name__ == "get_lineage"
        assert guarded.__doc__ == "Trace lineage."


class TestGreetings:
    """"hi" is not a catalog question, and answering it like one is expensive.

    Left to the agent, "hi" triggered a wildcard search across the whole
    catalog and an answer that name-dropped an unrelated dataset URN: model
    calls and a chunk of the per-minute token budget spent to say hello.
    """

    def test_a_greeting_is_answered_without_the_model(self):
        for greeting in ["hi", "Hello", "hey", "yo", "  hi  ", "hello!", "thanks"]:
            assert greeting_reply(greeting) is not None, greeting

    def test_the_reply_says_what_to_ask_for(self):
        assert "lineage" in greeting_reply("hi").lower()

    def test_everything_that_is_not_small_talk_is_left_to_the_router(self):
        # Including the questions this function used to answer from a list of
        # phrases. Deciding "who are you" is not small talk is the router's
        # job now, and it handles the wordings the list kept missing.
        for question in [
            "Which tables feed the orders fact table?",
            "hi, which tables feed orders?",
            "who owns customers",
            "what data do we have?",
            "who are you",
            "which model are you using",
            "whats date today",
        ]:
            assert greeting_reply(question) is None, question


class TestTheRepliesTheRouterUnlocks:
    """What the app says when a question is not one for the catalog.

    Which reply applies is the router's decision, made by the model. These
    tests cover the words themselves — an earlier version of this file matched
    the words to a list of phrases, and the list was rewritten once per new
    wording until it was clear no list would ever be finished.
    """

    def test_the_app_card_names_the_app_and_what_it_reads(self):
        reply = about_app_reply()
        assert "CatalogPilot" in reply
        assert "DataHub" in reply

    def test_the_app_card_names_the_configured_model(self):
        assert "gemini-3.5-flash-lite" in about_app_reply("gemini-3.5-flash-lite")

    def test_the_app_card_says_nothing_about_a_model_it_does_not_know(self):
        # A reply reading "running None" is worse than one that leaves the
        # question of which model alone.
        reply = about_app_reply()
        assert "None" not in reply
        assert "model" not in reply.lower()

    def test_the_off_topic_reply_says_what_to_ask_instead(self):
        assert "catalog" in OFF_TOPIC_REPLY.lower()
        assert "lineage" in OFF_TOPIC_REPLY.lower()


class TestClassifyingWithGemini:
    """The wrapper that hands the router a real model call.

    The SDK is never reached here: the test replaces the generator, which is
    the only part that would touch the network.
    """

    CONFIG = Config(
        google_api_key="key",
        gemini_model="gemini-3.5-flash-lite",
        gms_url="http://localhost:8080",
        gms_token="token",
    )

    def test_the_models_answer_is_returned(self, monkeypatch):
        monkeypatch.setattr(
            "catalogpilot.agent._gemini_generator",
            lambda config: (lambda prompt: "about_app"),
        )
        assert classify_with_gemini("who are you", self.CONFIG) == "about_app"

    def test_a_model_that_cannot_be_built_still_lets_the_question_through(self, monkeypatch):
        # A missing SDK or a rejected key must cost the routing, not the
        # answer: the question goes to the catalog exactly as it did before
        # this router existed.
        def explode(config):
            raise RuntimeError("no SDK")

        monkeypatch.setattr("catalogpilot.agent._gemini_generator", explode)
        assert classify_with_gemini("who are you", self.CONFIG) == "catalog"


class TestQuestionGuard:
    """What someone types before they know what the app is for."""

    def test_a_real_question_passes(self):
        assert check_question("Which tables feed orders?") is None

    def test_empty_and_whitespace_are_not_worth_a_model_call(self):
        # A blank submit used to run the whole agent, spending a per-minute
        # token budget on nothing and looking broken while it did.
        for blank in ["", "   ", "\n\t "]:
            assert check_question(blank) is not None

    def test_a_pasted_wall_of_text_is_refused_before_it_is_sent(self):
        message = check_question("x" * (MAX_QUESTION_CHARS + 1))
        assert message is not None
        assert f"{MAX_QUESTION_CHARS:,}" in message, "say the limit in the message"

    def test_the_limit_itself_is_allowed(self):
        assert check_question("x" * MAX_QUESTION_CHARS) is None

    def test_the_refusal_says_what_to_do(self):
        assert "shorter" in check_question("x" * 5000).lower()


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


class ScriptedRunner(FakeRunner):
    """Replays a different event stream per run, so a retry can go differently."""

    def __init__(self, runs):
        super().__init__()
        self._runs = list(runs)

    def run_async(self, *, user_id=None, session_id=None, new_message=None, run_config=None):
        self.sent.append(new_message)
        self.run_configs.append(run_config)
        self.run_count += 1
        events = self._runs[min(self.run_count - 1, len(self._runs) - 1)]

        async def stream():
            for event in events:
                yield event

        return stream()


@pytest.mark.asyncio
async def test_an_ungrounded_answer_is_retried_before_being_shown():
    """The demo catalog is published data, so a plausible answer may be recalled."""
    runner = ScriptedRunner(
        [
            [FakeEvent([FakePart(text="Recalled answer.")], final=True)],
            grounded(FakeEvent([FakePart(text="Grounded answer.")], final=True)),
        ]
    )
    pilot = CatalogPilot(runner, "session-1")

    result = await pilot.answer("what feeds orders?")

    assert runner.run_count == 2, "an answer with no tool calls must be challenged"
    assert result.text == "Grounded answer."
    assert [c.name for c in result.tool_calls] == ["search"]


@pytest.mark.asyncio
async def test_the_app_searches_the_catalog_itself_when_the_model_will_not():
    """A dead end is not an acceptable answer for a user who asked a fair question.

    If the model keeps answering from its priors, CatalogPilot runs the catalog
    search itself and asks again with the results in hand, so the reply is still
    read from the catalog rather than guessed.
    """
    runner = ScriptedRunner(
        [
            [FakeEvent([FakePart(text="Recalled answer.")], final=True)],
            [FakeEvent([FakePart(text="Recalled again.")], final=True)],
            [FakeEvent([FakePart(text="Grounded from the search results.")], final=True)],
        ]
    )
    searched = []

    def fake_search(**kwargs):
        searched.append(kwargs)
        return {"searchResults": [{"entity": {"urn": "urn:li:dataset:orders"}}]}

    pilot = CatalogPilot(runner, "session-1", search=fake_search)

    result = await pilot.answer("what feeds orders?")

    assert searched, "the app must look in the catalog rather than give up"
    assert result.text == "Grounded from the search results."
    assert result.called("search"), "the search it ran itself is evidence and must be shown"


@pytest.mark.asyncio
async def test_an_empty_catalog_search_is_reported_not_dressed_up_as_an_answer():
    """"hi" matches nothing. Feeding that to the model yields "total: 0" as prose."""
    runner = ScriptedRunner([[FakeEvent([FakePart(text="Hello!")], final=True)]])

    def empty_search(**kwargs):
        return {"total": 0, "searchResults": []}

    pilot = CatalogPilot(runner, "session-1", search=empty_search)

    result = await pilot.answer("hi")

    assert "could not answer" in result.text.lower()
    assert result.tool_calls == ()


@pytest.mark.asyncio
async def test_the_fallback_search_failing_does_not_crash_the_answer():
    runner = ScriptedRunner([[FakeEvent([FakePart(text="Recalled answer.")], final=True)]])

    def broken_search(**kwargs):
        raise RuntimeError("GMS unreachable")

    pilot = CatalogPilot(runner, "session-1", search=broken_search)

    result = await pilot.answer("what feeds orders?")

    assert "could not" in result.text.lower()
    assert result.tool_calls == ()


@pytest.mark.asyncio
async def test_a_persistently_ungrounded_answer_is_reported_not_presented():
    """Showing a confident guess as if it came from the catalog is the worst outcome."""
    pilot, runner = make_pilot([FakeEvent([FakePart(text="Recalled answer.")], final=True)])

    result = await pilot.answer("what feeds orders?")

    assert runner.run_count == 2, "should have retried once"
    assert "Recalled answer." not in result.text
    assert "guess" in result.text.lower()
    assert result.tool_calls == ()


@pytest.mark.asyncio
async def test_a_follow_up_may_reuse_evidence_from_earlier_in_the_conversation():
    """'And who owns it?' need not re-search when the first turn already looked."""
    runner = ScriptedRunner(
        [
            grounded(FakeEvent([FakePart(text="Grounded answer.")], final=True)),
            [FakeEvent([FakePart(text="Ian Chen owns it.")], final=True)],
        ]
    )
    pilot = CatalogPilot(runner, "session-1")

    await pilot.answer("what feeds orders?")
    assert runner.run_count == 1

    follow_up = await pilot.answer("and who owns it?")

    assert runner.run_count == 2, "a follow-up must not be challenged or retried"
    assert follow_up.text == "Ian Chen owns it."


@pytest.mark.asyncio
async def test_the_grounding_retry_names_the_problem_to_the_model():
    pilot, runner = make_pilot([FakeEvent([FakePart(text="Recalled answer.")], final=True)])

    await pilot.answer("what feeds orders?")

    assert "without calling any tools" in runner.sent[1]
    assert "what feeds orders?" in runner.sent[1]


@pytest.mark.asyncio
async def test_save_tells_the_agent_not_to_ask_for_confirmation():
    """save_document's own description tells the agent to confirm first, which stalls the save."""
    pilot, runner = make_pilot(
        [
            FakeEvent([FakePart(function_call=FakeCall(SAVE_TOOL_NAME, {"title": "T"}))]),
            FakeEvent([FakePart(text="Saved.")], final=True),
        ]
    )

    await pilot.save_insight("CatalogPilot: what feeds orders", "body")

    sent = runner.sent[0]
    assert "Do not ask for confirmation" in sent
    assert "CatalogPilot: what feeds orders" in sent

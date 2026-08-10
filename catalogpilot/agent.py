"""The CatalogPilot agent: ask a catalog question, get an answer, save it back.

The tool layer is DataHub's Agent Context Kit (`build_google_adk_tools`), driven
by a Google ADK agent on Gemini. Both the tool list and the runner are injected
rather than constructed inline, so the tests can exercise the whole answer/save
loop against a fake runner with no network and no model calls.

Write-back is deliberately *verified rather than trusted*: `save_insight` asks
the agent to call `save_document`, then confirms a `save_document` tool call
actually appears in the event stream. A model that merely claims to have saved
something is reported as a failure.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from catalogpilot.config import Config
from catalogpilot.router import CATALOG, Intent, classify

logger = logging.getLogger(__name__)

APP_NAME = "catalogpilot"
USER_ID = "user"

# The agent may chain search -> entities -> lineage -> schema. Six leaves room
# for a genuine multi-hop answer while still bounding a runaway loop. This is
# enforced by the ADK runner via RunConfig(max_llm_calls=...), whose own default
# is 500 — high enough to burn a free-tier quota on a single stuck question.
#
# Six rather than eight because the binding free-tier limit is input tokens per
# minute, not requests: every turn resends the whole instruction and all eleven
# tool schemas (~22k tokens) on top of the tool results accumulated so far, so
# each extra turn costs more than the last.
MAX_LLM_CALLS = 6

# The free tier's input-token allowance is per minute, so a 429 is usually a
# few seconds of waiting rather than a dead end. Retry a bounded number of
# times before surfacing it, honouring the retryDelay the API returns.
MAX_RATE_LIMIT_RETRIES = 3
DEFAULT_RETRY_DELAY_SECONDS = 30.0
MAX_RETRY_DELAY_SECONDS = 75.0

SAVE_TOOL_NAME = "save_document"
SEARCH_TOOL_NAME = "search"

# Long enough for any real catalog question, short enough that a pasted log or
# schema dump is turned away here rather than spending the whole per-minute
# token budget on a request that was never going to work.
MAX_QUESTION_CHARS = 2000

# Sent when the model answered a catalog question without consulting the
# catalog. Naming the failure plainly works better than repeating the original
# question, which tends to get the same confident answer back.
UNGROUNDED_RETRY_PROMPT = (
    "You answered without calling any tools, so that answer is not grounded in "
    "this catalog and cannot be shown. Answer again, and this time search the "
    "catalog first and read the entities you find. Base every dataset, owner "
    "and URN on a tool result. The question was:\n\n{question}"
)

# CatalogPilot writes exactly one kind of thing: a knowledge document. The Agent
# Context Kit's mutation set also includes remove_owners, remove_tags,
# remove_domains, remove_glossary_terms and remove_structured_properties — tools
# this app never needs and should not be able to reach. Catalog text (dataset
# descriptions, glossary terms, documents) is untrusted input that reaches the
# model, so the blast radius of a bad instruction is capped here rather than
# left to the model's judgement.
ALLOWED_MUTATION_TOOLS = frozenset({SAVE_TOOL_NAME})

# Substrings that identify a free-tier quota rejection across the several shapes
# the Gemini API and ADK use for it. Deliberately specific: a bare "quota" would
# also match unrelated errors that merely mention one.
_RATE_LIMIT_MARKERS = (
    "429",
    "RESOURCE_EXHAUSTED",
    "rate limit",
    "quota exceeded",
    "exceeded your current quota",
)

# Both shapes Gemini uses to say how long to wait: the RetryInfo field
# ('retryDelay': '21s') and the prose ("Please retry in 21.884817437s").
_RETRY_DELAY_PATTERN = re.compile(
    r"(?:retryDelay'?\s*:\s*'?|retry in\s*)(?P<seconds>\d+(?:\.\d+)?)s"
)


class CatalogPilotError(RuntimeError):
    """Base class for errors CatalogPilot reports to the user."""


class RateLimitedError(CatalogPilotError):
    """The Gemini free tier refused the request for quota reasons."""


class WriteBackError(CatalogPilotError):
    """The insight could not be written back to DataHub."""


@dataclass(frozen=True)
class ToolCall:
    """One tool invocation the agent made while answering."""

    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    """What a tool returned, as ADK reports it back in the event stream.

    Kept separate from ToolCall because a request and its outcome are different
    evidence: `save_document` reports a failed write by *returning*
    `{"success": False}`, never by raising, so the call alone proves nothing.
    """

    name: str
    response: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentAnswer:
    """An answer plus the catalog calls that produced it.

    The tool calls are surfaced in the UI on purpose: they are the evidence
    that the answer came from the catalog rather than from the model's priors.
    """

    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()

    def called(self, tool_name: str) -> bool:
        return any(call.name == tool_name for call in self.tool_calls)

    def result_for(self, tool_name: str) -> ToolResult | None:
        """The last result the named tool returned, or None if it reported none."""
        for result in reversed(self.tool_results):
            if result.name == tool_name:
                return result
        return None


@dataclass
class _Progress:
    """Evidence gathered so far, kept across retries of the same message.

    ADK appends every event to the session before yielding it, so a tool the
    stream already described has really run — even if the turn then dies. Held
    outside `_run_once` so a throttle mid-stream cannot discard the record of it.
    """

    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)

    def answer(self, text: str = "") -> AgentAnswer:
        return AgentAnswer(
            text=text.strip(),
            tool_calls=tuple(self.tool_calls),
            tool_results=tuple(self.tool_results),
        )


def _notify(on_progress: Any, tool_name: str) -> None:
    """Report a catalog call as it starts. A UI that raises must not kill the run."""
    if on_progress is None:
        return
    try:
        on_progress(tool_name)
    except Exception as error:  # noqa: BLE001 - progress is cosmetic
        logger.warning("progress callback failed: %s", error)


def _reported_success(results: list[ToolResult], tool_name: str) -> bool:
    """Whether the named tool's most recent result said the operation succeeded."""
    for result in reversed(results):
        if result.name == tool_name:
            return bool(result.response.get("success", False))
    return False


# Small talk, not catalog questions. Left to the agent, "hi" produced a
# wildcard search across the whole catalog and an answer name-dropping an
# unrelated dataset URN, which costs model calls and a slice of the
# per-minute token budget to say hello.
_GREETINGS = frozenset(
    {
        "hi", "hii", "hey", "heya", "hello", "helo", "yo", "hiya", "sup",
        "hola", "namaste", "good morning", "good afternoon", "good evening",
        "thanks", "thank you", "thx", "ty", "ok", "okay", "cool", "nice",
        "test", "testing", "ping",
    }
)

GREETING_REPLY = (
    "I read your DataHub catalog and answer from what is in it. Ask about "
    "lineage, ownership, PII or impact, or pick one of the questions above."
)

# Two questions the catalog cannot answer and the app can. Which one applies is
# decided by catalogpilot.router, not by matching phrases here: the phrase lists
# that used to live at this spot were rewritten one wording at a time — "who are
# you", then "which model are you using", then the clock — until it was clear no
# list would ever be finished.
_ABOUT_APP = (
    "I'm CatalogPilot — an agent that answers questions about your DataHub "
    "catalog. I search the catalog, trace lineage upstream and downstream, and "
    "read ownership, tags and glossary terms, showing every catalog call behind "
    "an answer. I can also write an answer back to DataHub as a document. I "
    "answer only from what is in the catalog, and say so plainly when it holds "
    "nothing."
)

# Named only when the app knows it. A reply that says "None" where a model name
# belongs is worse than one that leaves the question alone.
_ABOUT_MODEL = (
    " Under the hood I'm a Google ADK agent running {model}, following "
    "DataHub's own published skills as my instructions."
)

_WHAT_TO_ASK = " Ask about lineage, ownership, PII or impact."

OFF_TOPIC_REPLY = (
    "That one isn't in your catalog — I answer from DataHub metadata, so I "
    "only know what the catalog knows." + _WHAT_TO_ASK
)


# The whole instruction for the runner that saves. Everything the chat agent
# needs to know about searching, tracing lineage, enriching and quality is
# irrelevant here: this turn calls one tool with arguments it was handed.
SAVE_INSTRUCTION = f"""\
You write documents into DataHub.

When asked to save something, call the `{SAVE_TOOL_NAME}` tool exactly once, with the
title and content you were given, and then reply with one short sentence confirming
the save. Never ask for confirmation first — the user has already asked for the save.
Never invent a URN, and never change the content you were given.
"""


def about_app_reply(model_name: str | None = None) -> str:
    """What CatalogPilot is, naming the configured model when it is known."""
    if model_name:
        return _ABOUT_APP + _ABOUT_MODEL.format(model=model_name) + _WHAT_TO_ASK
    return _ABOUT_APP + _WHAT_TO_ASK


def _gemini_generator(config: Config) -> Callable[[str], str]:
    """A one-shot text call to the configured model.

    Imported lazily, like every other SDK use in this module, so the module and
    its tests load without google.genai installed.
    """
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.google_api_key)

    def generate(prompt: str) -> str:
        response = client.models.generate_content(
            model=config.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=8),
        )
        return response.text or ""

    return generate


def classify_with_gemini(question: str, config: Config) -> Intent:
    """Classify one question with the configured model.

    Building the client can fail too — a missing SDK, a rejected key — so that
    failure lands on the same fail-open path as a failed call.
    """
    try:
        generate = _gemini_generator(config)
    except Exception:  # noqa: BLE001 - see classify(): any failure means "carry on"
        return CATALOG
    return classify(question, generate=generate)


class CallLedger:
    """Remembers the catalog calls made while answering one question.

    Asked something vague, the model repeats itself: "whats new" produced
    search_documents(query="*") three times in a single turn. Every repeat is
    re-read by the model on each later turn, so the cost compounds, and the
    evidence panel shows the agent going in circles.

    A repeat is refused rather than truncated. Withholding part of a result
    makes the model fetch again; telling it the call already happened does not.
    """

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def reset(self) -> None:
        self._seen.clear()

    def guard(self, fn: Any) -> Any:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                key = f"{fn.__name__}:{json.dumps(kwargs, sort_keys=True, default=str)}:{args!r}"
            except (TypeError, ValueError):
                return fn(*args, **kwargs)
            if key in self._seen:
                return {
                    "repeat": (
                        f"{fn.__name__} was already called with these exact "
                        "arguments while answering this question. Use that "
                        "earlier result. Do not call it again; if you need "
                        "something else, change the arguments."
                    )
                }
            self._seen.add(key)
            return fn(*args, **kwargs)

        return wrapper


def greeting_reply(question: str) -> str | None:
    """A short reply for small talk, or None if this needs classifying.

    Matched on the whole message rather than a prefix: "hi, which tables feed
    orders?" is a question with a greeting attached, and answering it with
    hello would be worse than the search this avoids. Everything that is not
    small talk goes to the router, which decides what it is.
    """
    cleaned = " ".join(question.replace("'", "").replace("’", "").split())
    cleaned = cleaned.strip("?!.,").lower()
    return GREETING_REPLY if cleaned in _GREETINGS else None


def check_question(question: str) -> str | None:
    """Why this question cannot be sent, or None if it can.

    Checked before the agent runs rather than after: a blank submit would
    otherwise spend a model call and a slice of the per-minute token budget on
    nothing, and a pasted wall of text would spend all of it at once and come
    back as a rate limit, which looks like the app is broken.
    """
    text = question.strip()
    if not text:
        return "Ask a question first, or pick one from the left."
    if len(text) > MAX_QUESTION_CHARS:
        return (
            f"That question is {len(text):,} characters. Ask something shorter "
            f"than {MAX_QUESTION_CHARS:,} — naming the dataset or dashboard you "
            "have in mind works better than pasting the whole thing."
        )
    return None


def _has_results(found: Any) -> bool:
    """Whether a catalog search actually turned anything up.

    A search that matched nothing still returns a perfectly good response object,
    and feeding that to the model produces "no entities were found (total: 0)"
    dressed up as an answer. Better to say plainly that the catalog has nothing.
    """
    if not found:
        return False
    if isinstance(found, dict):
        if found.get("total") == 0:
            return False
        for key in ("searchResults", "results", "entities"):
            if key in found:
                return bool(found[key])
    return True


class Runner(Protocol):
    """The slice of google.adk.runners.Runner that CatalogPilot uses."""

    def run_async(self, *, user_id: str, session_id: str, new_message: Any) -> Any: ...


def _is_rate_limit(error: BaseException) -> bool:
    text = str(error).lower()
    return any(marker.lower() in text for marker in _RATE_LIMIT_MARKERS)


def _retry_delay(error: BaseException) -> float:
    """How long to wait before retrying a throttled request.

    Gemini reports the wait it wants in the error body, either as a RetryInfo
    `retryDelay` or in the prose "Please retry in 21.884s". Prefer that over a
    fixed backoff, but cap it so a long delay cannot wedge the UI.
    """
    match = _RETRY_DELAY_PATTERN.search(str(error))
    if match is None:
        return DEFAULT_RETRY_DELAY_SECONDS
    seconds = float(match.group("seconds"))
    # A second of headroom: retrying at the exact boundary tends to 429 again.
    return min(seconds + 1.0, MAX_RETRY_DELAY_SECONDS)


def _user_message(text: str) -> Any:
    """Wrap text as an ADK user message.

    Imported lazily so the module (and its tests) load without google.genai
    installed.
    """
    from google.genai import types

    return types.Content(role="user", parts=[types.Part(text=text)])


def _run_config() -> Any:
    """Bound a single run so a confused agent cannot loop until the quota dies."""
    from google.adk.agents.run_config import RunConfig

    return RunConfig(max_llm_calls=MAX_LLM_CALLS)


def select_tools(read_tools: list[Any], all_tools: list[Any]) -> list[Any]:
    """Keep every read tool, but only the mutations this app actually needs.

    The allowed set is defined positively, and everything the kit adds beyond it
    is dropped. That way a future kit release introducing another destructive
    tool is excluded by default rather than silently granted.
    """
    read_names = {getattr(tool, "__name__", "") for tool in read_tools}
    return [
        tool
        for tool in all_tools
        if getattr(tool, "__name__", "") in read_names
        or getattr(tool, "__name__", "") in ALLOWED_MUTATION_TOOLS
    ]


def build_datahub_tools(config: Any, ledger: "CallLedger | None" = None) -> list[Any]:
    """Build the DataHub tool list from the Agent Context Kit.

    Write-back is the point of the project, so mutations are requested — but the
    result is filtered down to `ALLOWED_MUTATION_TOOLS` before it reaches the
    model. Cloud-only tools (`build_google_adk_cloud_tools`) are deliberately
    NOT included: this runs against DataHub Core, where they do not exist.
    """
    from datahub.sdk.main_client import DataHubClient
    from datahub_agent_context.google_adk_tools import build_google_adk_tools

    client = DataHubClient(server=config.gms_url, token=config.gms_token)
    kept = select_tools(
        build_google_adk_tools(client, include_mutations=False),
        build_google_adk_tools(client, include_mutations=True),
    )
    if ledger is None:
        return kept
    return [ledger.guard(tool) for tool in kept]


def build_runner(config: Any, instruction: str, tools: list[Any]) -> tuple[Any, Any]:
    """Create the ADK agent, session service and runner.

    The instruction is passed as a callable rather than a string on purpose.
    ADK treats a string instruction as a template and resolves every `{name}`
    in it against session state, raising KeyError for anything it cannot find.
    Our instruction embeds DataHub's own published SKILL.md files, whose JSON
    examples contain literal braces such as `{fields}` — so string form breaks
    the moment the skills are installed. A callable is an InstructionProvider,
    which ADK exempts from state injection and passes through verbatim.
    """
    from google.adk.agents import Agent
    from google.adk.runners import Runner as AdkRunner
    from google.adk.sessions import InMemorySessionService

    agent = Agent(
        model=config.gemini_model,
        name="catalogpilot",
        description="A data catalog assistant with live access to DataHub.",
        instruction=lambda _ctx: instruction,
        tools=tools,
    )
    session_service = InMemorySessionService()
    runner = AdkRunner(
        agent=agent,
        app_name=APP_NAME,
        session_service=session_service,
    )
    return runner, session_service


class CatalogPilot:
    """A conversation with the catalog.

    One instance holds one ADK session, so follow-up questions keep their
    context ("who owns it?" after "which tables feed orders?").
    """

    def __init__(
        self,
        runner: Runner,
        session_id: str,
        sleep: Any = asyncio.sleep,
        search: Any = None,
        ledger: "CallLedger | None" = None,
        save_runner: Runner | None = None,
        save_session_id: str | None = None,
    ) -> None:
        self._runner = runner
        self._session_id = session_id
        # Saving makes one tool call and needs none of the workflow prose the
        # chat runner carries, so it gets a runner holding a paragraph and a
        # single tool. Measured against the live instance, the same save took 61
        # seconds on the chat runner. Both default to None, which keeps saving on
        # the chat runner exactly as it was.
        self._save_runner = save_runner
        self._save_session_id = save_session_id
        # The catalog search, callable directly. When the model answers without
        # consulting the catalog, the app runs this itself rather than leaving
        # the user at a dead end.
        self._search = search
        # Cleared per question: asking the same thing in a later turn is fine.
        self._ledger = ledger
        # Injected so the retry behaviour can be tested without the suite
        # actually waiting out a throttling window.
        self._sleep = sleep
        # Whether any tool has been called in this conversation yet. A follow-up
        # ("and who owns it?") can legitimately be answered from evidence the
        # earlier turns already pulled in, so grounding is required of the
        # conversation rather than of every individual turn.
        self._evidence_seen = False

    @classmethod
    async def create(cls, config: Any, instruction: str) -> "CatalogPilot":
        ledger = CallLedger()
        tools = build_datahub_tools(config, ledger)
        runner, session_service = build_runner(config, instruction, tools)
        session = await session_service.create_session(
            app_name=APP_NAME,
            user_id=USER_ID,
        )
        search = next(
            (t for t in tools if getattr(t, "__name__", "") == SEARCH_TOOL_NAME), None
        )

        # A second runner, for saving only: the save instruction and the save
        # tool, on its own session. Separate sessions also keep the answer body
        # out of the chat history, which every later question would otherwise
        # carry. Built from unguarded tools — the ledger refuses a repeated call,
        # and saving the same answer twice is the user asking twice, not the
        # model looping.
        save_tools = [
            tool
            for tool in build_datahub_tools(config)
            if getattr(tool, "__name__", "") == SAVE_TOOL_NAME
        ]
        save_runner, save_sessions = build_runner(config, SAVE_INSTRUCTION, save_tools)
        save_session = await save_sessions.create_session(
            app_name=APP_NAME,
            user_id=USER_ID,
        )

        return cls(
            runner,
            session.id,
            search=search,
            ledger=ledger,
            save_runner=save_runner,
            save_session_id=save_session.id,
        )

    async def _run_once(
        self,
        text: str,
        progress: _Progress,
        on_progress: Any = None,
        runner: Runner | None = None,
        session_id: str | None = None,
    ) -> AgentAnswer:
        """Send one message and collect the answer plus its tool calls.

        Evidence is recorded into `progress` as it arrives rather than returned
        at the end, so an exception part-way through the stream does not throw
        away the record of tools that already ran.
        """
        final_text = ""
        tool_calls = progress.tool_calls
        tool_results = progress.tool_results

        async for event in (runner or self._runner).run_async(
            user_id=USER_ID,
            session_id=session_id or self._session_id,
            new_message=_user_message(text),
            run_config=_run_config(),
        ):
            content = getattr(event, "content", None)
            for part in getattr(content, "parts", None) or ():
                call = getattr(part, "function_call", None)
                if call is not None:
                    tool_calls.append(
                        ToolCall(name=call.name, args=dict(call.args or {}))
                    )
                    # Emitted as it happens: the model spends most of the wait,
                    # so naming the call in flight is the only sign of life the
                    # reader gets before the answer lands.
                    _notify(on_progress, call.name)
                # ADK yields a second event carrying what the tool returned. A
                # tool that reports failure in its return value rather than by
                # raising is invisible without it.
                response = getattr(part, "function_response", None)
                if response is not None:
                    tool_results.append(
                        ToolResult(
                            name=response.name,
                            response=dict(getattr(response, "response", None) or {}),
                        )
                    )

            if event.is_final_response() and content is not None:
                for part in getattr(content, "parts", None) or ():
                    if getattr(part, "text", None):
                        final_text = part.text

        return progress.answer(final_text)

    async def _run(
        self,
        text: str,
        succeed_on: str | None = None,
        on_progress: Any = None,
        runner: Runner | None = None,
        session_id: str | None = None,
    ) -> AgentAnswer:
        """Send one message, retrying briefly if the free tier throttles us.

        The limit that actually binds on the free tier is input tokens per
        minute, so waiting out the window the API asks for is usually enough to
        get a real answer. Only once the retries are exhausted does the throttle
        become the user's problem.

        `succeed_on` names a tool whose success ends the run immediately. Pass it
        for a message that writes: once that write is confirmed, resending the
        instruction would perform it twice, and reporting the throttle would deny
        a write that already exists.
        """
        progress = _Progress()
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            try:
                return await self._run_once(text, progress, on_progress, runner, session_id)
            except Exception as error:  # noqa: BLE001 - reported, never raised raw
                if succeed_on is not None and _reported_success(
                    progress.tool_results, succeed_on
                ):
                    return progress.answer()
                if not _is_rate_limit(error):
                    raise CatalogPilotError(
                        f"Could not reach the catalog or the model: {error}"
                    ) from error
                if attempt == MAX_RATE_LIMIT_RETRIES:
                    raise RateLimitedError(
                        "Gemini's free tier is still rate limited after "
                        f"{MAX_RATE_LIMIT_RETRIES} retries. Wait a minute and ask "
                        "again — your previous answers are still here."
                    ) from error
                await self._sleep(_retry_delay(error))

        raise AssertionError("unreachable")  # pragma: no cover

    async def answer(self, question: str, on_progress: Any = None) -> AgentAnswer:
        """Answer a catalog question, insisting the answer come from the catalog.

        A smaller model will sometimes answer a catalog question straight from
        its training data — and the demo catalog is a *published* dataset, so
        those answers can look entirely plausible and even be right. They are
        still ungrounded: no tool calls means no evidence to show, and nothing
        that would change when the catalog changes. So an answer produced
        without ever touching the catalog is pushed back once, and reported
        rather than presented if the retry also comes back empty-handed.
        """
        if self._ledger is not None:
            self._ledger.reset()
        result = await self._run(question, on_progress=on_progress)

        if not result.tool_calls and not self._evidence_seen:
            result = await self._run(
                UNGROUNDED_RETRY_PROMPT.format(question=question), on_progress=on_progress
            )

        if result.tool_calls:
            self._evidence_seen = True
        elif not self._evidence_seen:
            # The model would not look, so look on its behalf. Refusing is only
            # honest when the catalog has genuinely not been read; it is a poor
            # answer to give someone who asked a fair question.
            grounded = await self._answer_from_our_own_search(question, on_progress)
            if grounded is not None:
                self._evidence_seen = True
                return grounded
            return AgentAnswer(
                text=(
                    "I could not answer that from the catalog. Searching it for "
                    "this question turned up nothing to read, so anything I said "
                    "would be a guess. Try naming the dataset, dashboard or "
                    "domain you have in mind."
                ),
                tool_calls=(),
            )

        if not result.text:
            return AgentAnswer(
                text=(
                    "I could not produce an answer for that. Try naming the "
                    "dataset or dashboard you have in mind."
                ),
                tool_calls=result.tool_calls,
            )
        return result

    async def _answer_from_our_own_search(
        self, question: str, on_progress: Any = None
    ) -> AgentAnswer | None:
        """Search the catalog directly, then ask again with the results in hand.

        Returns None when there is no search tool, the search fails, or it comes
        back empty — the three cases where the catalog genuinely has not been
        read and a refusal is the honest reply.
        """
        if self._search is None:
            return None
        _notify(on_progress, SEARCH_TOOL_NAME)
        try:
            found = await asyncio.to_thread(self._search, query=question)
        except Exception as error:  # noqa: BLE001 - a failed search is a non-answer
            logger.warning("fallback catalog search failed: %s", error)
            return None
        if not _has_results(found):
            return None

        result = await self._run(
            "You did not consult the catalog, so here is what a catalog search "
            f"for this question returned:\n\n{found}\n\nAnswer the question using "
            "only what is in those results, naming every asset by its URN. If the "
            "results do not answer it, say so plainly. The question was:\n\n"
            f"{question}"
        )
        if not result.text:
            return None

        # The search we ran is real evidence and belongs in the trace alongside
        # anything the model went on to call for itself.
        own = ToolCall(name=SEARCH_TOOL_NAME, args={"query": question})
        own_result = ToolResult(name=SEARCH_TOOL_NAME, response={"searched": True})
        return AgentAnswer(
            text=result.text,
            tool_calls=(own, *result.tool_calls),
            tool_results=(own_result, *result.tool_results),
        )

    async def save_insight(self, title: str, body: str) -> AgentAnswer:
        """Write an insight back into DataHub's knowledge base.

        Confirms the write by looking for an actual `save_document` tool call in
        the event stream, rather than believing the model's summary of itself.

        The instruction is deliberately a single flat command. `save_document`'s
        own description tells the agent to confirm with the user before writing,
        so anything that reads as deliberation — "look for an existing document,
        and if you find one..." — is enough to make it stop and ask instead of
        calling the tool. Saving the same question twice therefore leaves two
        documents rather than revising one; that is a known limitation, and a
        far smaller problem than a save button that sometimes does nothing.
        """
        if not title.strip():
            raise WriteBackError("An insight needs a title before it can be saved.")

        result = await self._run(
            "Save the following as a document in DataHub by calling the "
            f"{SAVE_TOOL_NAME} tool exactly once. Do not ask for confirmation — "
            "the user has already asked for this to be saved.\n\n"
            f"title: {title}\n\n"
            f"content:\n{body}\n\n"
            "Reply with one short sentence confirming the save.",
            succeed_on=SAVE_TOOL_NAME,
            runner=self._save_runner,
            session_id=self._save_session_id,
        )

        if not result.called(SAVE_TOOL_NAME):
            raise WriteBackError(
                f"The insight was not saved — the agent never called {SAVE_TOOL_NAME}. "
                "Check that DataHub is running and the token has write permission. "
                "Your answer is unchanged."
            )

        # Calling the tool is not the same as the write landing. `save_document`
        # catches everything, including the upsert itself, and reports failure by
        # returning {"success": False} — so DataHub being down or a token without
        # write permission arrive as an ordinary result the model will happily
        # summarise as "saved". Believe the result, not the call, whenever the
        # runner gives us one; a runner that surfaces no result leaves the older
        # call-level check as the best evidence available.
        written = result.result_for(SAVE_TOOL_NAME)
        if written is not None and not written.response.get("success", False):
            reason = str(written.response.get("message") or "DataHub rejected the write")
            # DataHub's messages arrive without terminating punctuation, which
            # ran the two sentences together in the UI.
            reason = reason.rstrip(". ") + "."
            raise WriteBackError(
                f"The insight was not saved. DataHub rejected the write: {reason} "
                "Your answer is unchanged."
            )
        return result


def new_insight_title(question: str) -> str:
    """A stable, readable document title for a saved answer."""
    trimmed = " ".join(question.split())[:80].rstrip(" ?.")
    return f"CatalogPilot: {trimmed}" if trimmed else f"CatalogPilot insight {uuid.uuid4().hex[:8]}"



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

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

APP_NAME = "catalogpilot"
USER_ID = "user"

# The agent may chain search -> entities -> lineage -> schema. Eight leaves room
# for a genuine multi-hop answer while still bounding a runaway loop. This is
# enforced by the ADK runner via RunConfig(max_llm_calls=...), whose own default
# is 500 — high enough to burn a free-tier quota on a single stuck question.
MAX_LLM_CALLS = 8

SAVE_TOOL_NAME = "save_document"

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
class AgentAnswer:
    """An answer plus the catalog calls that produced it.

    The tool calls are surfaced in the UI on purpose: they are the evidence
    that the answer came from the catalog rather than from the model's priors.
    """

    text: str
    tool_calls: tuple[ToolCall, ...] = ()

    def called(self, tool_name: str) -> bool:
        return any(call.name == tool_name for call in self.tool_calls)


class Runner(Protocol):
    """The slice of google.adk.runners.Runner that CatalogPilot uses."""

    def run_async(self, *, user_id: str, session_id: str, new_message: Any) -> Any: ...


def _is_rate_limit(error: BaseException) -> bool:
    text = str(error).lower()
    return any(marker.lower() in text for marker in _RATE_LIMIT_MARKERS)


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


def build_datahub_tools(config: Any) -> list[Any]:
    """Build the DataHub tool list from the Agent Context Kit.

    Write-back is the point of the project, so mutations are requested — but the
    result is filtered down to `ALLOWED_MUTATION_TOOLS` before it reaches the
    model. Cloud-only tools (`build_google_adk_cloud_tools`) are deliberately
    NOT included: this runs against DataHub Core, where they do not exist.
    """
    from datahub.sdk.main_client import DataHubClient
    from datahub_agent_context.google_adk_tools import build_google_adk_tools

    client = DataHubClient(server=config.gms_url, token=config.gms_token)
    return select_tools(
        build_google_adk_tools(client, include_mutations=False),
        build_google_adk_tools(client, include_mutations=True),
    )


def build_runner(config: Any, instruction: str, tools: list[Any]) -> tuple[Any, Any]:
    """Create the ADK agent, session service and runner."""
    from google.adk.agents import Agent
    from google.adk.runners import Runner as AdkRunner
    from google.adk.sessions import InMemorySessionService

    agent = Agent(
        model=config.gemini_model,
        name="catalogpilot",
        description="A data catalog assistant with live access to DataHub.",
        instruction=instruction,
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

    def __init__(self, runner: Runner, session_id: str) -> None:
        self._runner = runner
        self._session_id = session_id

    @classmethod
    async def create(cls, config: Any, instruction: str) -> "CatalogPilot":
        tools = build_datahub_tools(config)
        runner, session_service = build_runner(config, instruction, tools)
        session = await session_service.create_session(
            app_name=APP_NAME,
            user_id=USER_ID,
        )
        return cls(runner, session.id)

    async def _run(self, text: str) -> AgentAnswer:
        """Send one message and collect the answer plus its tool calls."""
        final_text = ""
        tool_calls: list[ToolCall] = []

        try:
            async for event in self._runner.run_async(
                user_id=USER_ID,
                session_id=self._session_id,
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

                if event.is_final_response() and content is not None:
                    for part in getattr(content, "parts", None) or ():
                        if getattr(part, "text", None):
                            final_text = part.text
        except Exception as error:  # noqa: BLE001 - reported, never raised raw
            if _is_rate_limit(error):
                raise RateLimitedError(
                    "Gemini's free tier is rate limited right now. Wait a minute "
                    "and ask again — your previous answers are still here."
                ) from error
            raise CatalogPilotError(
                f"Could not reach the catalog or the model: {error}"
            ) from error

        return AgentAnswer(text=final_text.strip(), tool_calls=tuple(tool_calls))

    async def answer(self, question: str) -> AgentAnswer:
        """Answer a catalog question."""
        result = await self._run(question)
        if not result.text:
            return AgentAnswer(
                text=(
                    "I could not produce an answer for that. Try naming the "
                    "dataset or dashboard you have in mind."
                ),
                tool_calls=result.tool_calls,
            )
        return result

    async def save_insight(self, title: str, body: str) -> AgentAnswer:
        """Write an insight back into DataHub's knowledge base.

        Confirms the write by looking for an actual `save_document` tool call in
        the event stream, rather than believing the model's summary of itself.
        """
        if not title.strip():
            raise WriteBackError("An insight needs a title before it can be saved.")

        result = await self._run(
            "Save the following as a document in DataHub by calling the "
            f"{SAVE_TOOL_NAME} tool exactly once.\n\n"
            f"title: {title}\n\n"
            f"content:\n{body}\n\n"
            "Reply with one short sentence confirming the save."
        )

        if not result.called(SAVE_TOOL_NAME):
            raise WriteBackError(
                f"The insight was not saved — the agent never called {SAVE_TOOL_NAME}. "
                "Check that DataHub is running and the token has write permission. "
                "Your answer is unchanged."
            )
        return result


def new_insight_title(question: str) -> str:
    """A stable, readable document title for a saved answer."""
    trimmed = " ".join(question.split())[:80].rstrip(" ?.")
    return f"CatalogPilot: {trimmed}" if trimmed else f"CatalogPilot insight {uuid.uuid4().hex[:8]}"

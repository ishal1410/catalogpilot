"""Decide what kind of question arrived, before the catalog is charged for it.

The agent's only reflex is to search. Asked "who are you" it searched for that
phrase and matched a GDPR glossary term; asked the date it read five datasets
to explain that the date is not metadata. Phrase lists were tried first, and
each one held until the next wording, so the question is classified here
instead — by the model, which handles wordings no list anticipates.

`classify` takes the model call as an argument. That keeps this module pure: it
imports without google.genai, and its tests run offline.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

Intent = Literal["catalog", "about_app", "off_topic"]

CATALOG: Intent = "catalog"
ABOUT_APP: Intent = "about_app"
OFF_TOPIC: Intent = "off_topic"

_LABELS: tuple[Intent, ...] = (CATALOG, ABOUT_APP, OFF_TOPIC)

ROUTER_PROMPT = """\
You classify one message sent to CatalogPilot, an assistant that answers
questions about a DataHub data catalog: datasets, dashboards, columns,
lineage, ownership, tags, glossary terms and data quality.

Reply with exactly one of these words and nothing else:

catalog - the message asks about data, or about anything that could be in the
  catalog. "who owns customers", "which dbt models do we have", "what changed
  today", "if orders breaks, what goes down".
about_app - the message asks about CatalogPilot itself: who or what it is,
  what it can do, how it works, which model or company is behind it.
  "who are you", "which model are you using", "what can you do".
off_topic - anything else: the date or time, the weather, arithmetic, world
  knowledge, chit-chat. "whats the date", "tell me a joke", "what is 2 + 2".

When the message names or implies data, a table, a dashboard, a column, an
owner or a domain, choose catalog.

Message: {question}
Answer:"""


def build_prompt(question: str) -> str:
    """The classification prompt for one message."""
    return ROUTER_PROMPT.format(question=question.strip())


def classify(question: str, *, generate: Callable[[str], str]) -> Intent:
    """Which of the three kinds of question this is.

    Fails open. An exception, an empty reply, a word that is not a label, or a
    reply naming two labels all return `catalog`: the path the app took before
    this router existed. A router that breaks must cost a wasted search, never
    a refusal — the free tier throttles, and a throttled minute must not turn
    into the app declining to do its job.
    """
    try:
        answer = generate(build_prompt(question))
    except Exception:  # noqa: BLE001 - any model failure means "carry on as before"
        return CATALOG

    cleaned = (answer or "").strip().lower()
    matched = [label for label in _LABELS if label in cleaned]
    return matched[0] if len(matched) == 1 else CATALOG

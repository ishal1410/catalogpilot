# Intent Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Classify every question before the catalog is charged for it, so "who are you", "which model are you using" and "whats date today" stop spending wildcard searches.

**Architecture:** A pure `classify()` in a new `catalogpilot/router.py` takes an injected `generate` callable and returns one of three labels. `agent.py` supplies the real Gemini call and holds the two static replies. `app.py` dispatches on the label. The regex phrase lists are deleted; their questions become the router's test fixtures.

**Tech Stack:** Python 3.11+, `google-genai` (already present via ADK), Streamlit, pytest.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-08-10-intent-router-design.md`.
- Router **fails open**: exception, timeout, unknown word, or ambiguous output → `"catalog"`.
- `router.py` must import without `google.genai` installed — no module-level SDK import.
- Labels are exactly `"catalog"`, `"about_app"`, `"off_topic"`. Same spelling in prompt, parser, and dispatch.
- Router call uses `config.gemini_model` (default `gemini-3.5-flash-lite`), `temperature=0`, `max_output_tokens=8`.
- Run tests with the venv interpreter: `./.venv/Scripts/python.exe -m pytest`.
- Existing tests stay green apart from the phrase-list tests this plan explicitly converts.
- Comments explain *why*, in the voice of the surrounding code; no comment restates the line below it.

---

## File Structure

| File | Responsibility |
|---|---|
| `catalogpilot/router.py` (create) | The prompt, the label type, and `classify()`. Pure — no network, no SDK import. |
| `catalogpilot/agent.py` (modify) | Delete phrase lists. Hold `about_app_reply()`, `OFF_TOPIC_REPLY`, and `classify_with_gemini()` — the one function that calls Gemini. |
| `app.py` (modify) | `ask()` dispatches on the label. Catalog path untouched. |
| `tests/test_router.py` (create) | `classify()` against a fake generator, plus the fixture table of real questions. |
| `tests/test_agent.py` (modify) | Convert `TestQuestionsAboutTheAssistant` / `TestQuestionsTheCatalogCannotAnswer` into reply tests; keep greeting tests. |

---

### Task 1: The router

**Files:**
- Create: `catalogpilot/router.py`
- Test: `tests/test_router.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Intent = Literal["catalog", "about_app", "off_topic"]`; `CATALOG: Intent`, `ABOUT_APP: Intent`, `OFF_TOPIC: Intent`; `ROUTER_PROMPT: str`; `build_prompt(question: str) -> str`; `classify(question: str, *, generate: Callable[[str], str]) -> Intent`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_router.py`:

```python
"""The step that decides what kind of question arrived.

Every test here runs offline: `classify` takes the model call as an argument,
so the fake below stands in for Gemini.
"""

from __future__ import annotations

import pytest

from catalogpilot.router import (
    ABOUT_APP,
    CATALOG,
    OFF_TOPIC,
    ROUTER_PROMPT,
    build_prompt,
    classify,
)


def replying(text):
    """A stand-in model that always answers `text`."""
    return lambda prompt: text


def raising(error):
    def generate(prompt):
        raise error

    return generate


class TestLabels:
    def test_each_label_round_trips(self):
        assert classify("who owns orders", generate=replying("catalog")) == CATALOG
        assert classify("who are you", generate=replying("about_app")) == ABOUT_APP
        assert classify("whats the date", generate=replying("off_topic")) == OFF_TOPIC

    def test_case_and_whitespace_do_not_matter(self):
        assert classify("who are you", generate=replying("  ABOUT_APP\n")) == ABOUT_APP

    def test_a_label_wrapped_in_prose_is_still_read(self):
        # Small models pad single-word answers. "The label is: off_topic." is
        # the right answer wearing a sentence, and rejecting it would send a
        # correctly-classified question to the catalog.
        assert classify("whats the date", generate=replying("The label is: off_topic.")) == OFF_TOPIC


class TestFailingOpen:
    """A broken router must degrade to today's behavior, never to a refusal.

    Failing to `off_topic` would turn every throttled minute into the app
    declining real catalog questions, which is far worse than a wasted search.
    """

    def test_an_unknown_word_is_treated_as_a_catalog_question(self):
        assert classify("who owns orders", generate=replying("banana")) == CATALOG

    def test_an_empty_reply_is_treated_as_a_catalog_question(self):
        assert classify("who owns orders", generate=replying("")) == CATALOG

    def test_two_labels_at_once_are_treated_as_a_catalog_question(self):
        assert classify("who are you", generate=replying("about_app or off_topic")) == CATALOG

    def test_a_raising_model_is_treated_as_a_catalog_question(self):
        assert classify("who owns orders", generate=raising(RuntimeError("429"))) == CATALOG


class TestPrompt:
    def test_the_prompt_names_every_label(self):
        # A prompt edit that dropped a label would make that label unreachable
        # while every test above still passed.
        for label in (CATALOG, ABOUT_APP, OFF_TOPIC):
            assert label in ROUTER_PROMPT

    def test_the_question_is_quoted_into_the_prompt(self):
        assert "which tables feed orders" in build_prompt("which tables feed orders")


class TestRealQuestions:
    """The questions that caused this router to exist.

    These assert the router's *contract* — that each label survives the round
    trip — against a fake model. Classification quality is checked by hand in
    the running app, where a real model does the labelling.
    """

    CATALOG_QUESTIONS = [
        "who owns customers",
        "which dbt models do we have",
        "who built the orders fact table",
        "which datasets changed today",
        "if the raw orders table breaks tomorrow, which dashboards go down?",
    ]

    ABOUT_APP_QUESTIONS = [
        "who are you",
        "which model are you using",
        "what can you do",
    ]

    OFF_TOPIC_QUESTIONS = [
        "whats date today",
        "whats the weather",
        "what is 2 + 2",
    ]

    @pytest.mark.parametrize("question", CATALOG_QUESTIONS)
    def test_catalog_questions_carry_their_label_through(self, question):
        assert classify(question, generate=replying("catalog")) == CATALOG

    @pytest.mark.parametrize("question", ABOUT_APP_QUESTIONS)
    def test_questions_about_the_app_carry_their_label_through(self, question):
        assert classify(question, generate=replying("about_app")) == ABOUT_APP

    @pytest.mark.parametrize("question", OFF_TOPIC_QUESTIONS)
    def test_off_topic_questions_carry_their_label_through(self, question):
        assert classify(question, generate=replying("off_topic")) == OFF_TOPIC
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/Scripts/python.exe -m pytest tests/test_router.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'catalogpilot.router'`

- [ ] **Step 3: Write minimal implementation**

Create `catalogpilot/router.py`:

```python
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

from typing import Callable, Literal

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/Scripts/python.exe -m pytest tests/test_router.py -q`
Expected: PASS — 17 passed

- [ ] **Step 5: Commit**

```bash
git add catalogpilot/router.py tests/test_router.py
git commit -m "Decide what kind of question arrived"
```

---

### Task 2: The two replies the router unlocks

**Files:**
- Modify: `catalogpilot/agent.py` — delete `_META_PATTERNS`, `_CLOCK_PATTERNS`, `CLOCK_REPLY`, `META_REPLY`, `_MODEL_SENTENCE`; add `about_app_reply`, `OFF_TOPIC_REPLY`; restore `greeting_reply`
- Modify: `tests/test_agent.py` — replace `TestQuestionsAboutTheAssistant` and `TestQuestionsTheCatalogCannotAnswer`
- Test: `tests/test_agent.py`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces: `about_app_reply(model_name: str | None = None) -> str`; `OFF_TOPIC_REPLY: str`; `greeting_reply(question: str) -> str | None` (back to one argument).

- [ ] **Step 1: Write the failing test**

In `tests/test_agent.py`, replace `class TestQuestionsAboutTheAssistant` and `class TestQuestionsTheCatalogCannotAnswer` entirely with:

```python
class TestTheRepliesTheRouterUnlocks:
    """What the app says when the router decides a question is not for the catalog."""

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


class TestGreetingsStillCostNothing:
    def test_a_greeting_is_answered_without_any_model_call(self):
        for greeting in ["hi", "Hello", "  hi  ", "hello!", "thanks"]:
            assert greeting_reply(greeting) is not None, greeting

    def test_everything_else_is_left_to_the_router(self):
        for question in [
            "who are you",
            "which model are you using",
            "whats date today",
            "who owns customers",
            "which tables feed orders",
        ]:
            assert greeting_reply(question) is None, question
```

Update the import block at the top of `tests/test_agent.py`:

```python
from catalogpilot.agent import (
    MAX_LLM_CALLS,
    OFF_TOPIC_REPLY,
    CatalogPilotError,
    RateLimitedError,
    WriteBackError,
    about_app_reply,
    check_question,
    greeting_reply,
    new_insight_title,
    select_tools,
)
```

Delete the `import datetime` line from `tests/test_agent.py` — the tests that used it are gone.

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/Scripts/python.exe -m pytest tests/test_agent.py -q`
Expected: FAIL — `ImportError: cannot import name 'about_app_reply' from 'catalogpilot.agent'`

- [ ] **Step 3: Write minimal implementation**

In `catalogpilot/agent.py`, delete `_META_PATTERNS`, `_CLOCK_PATTERNS`, `CLOCK_REPLY`, `META_REPLY` and `_MODEL_SENTENCE`. Keep `_GREETINGS` and `GREETING_REPLY` exactly as they are. In their place:

```python
# Two questions the catalog cannot answer and the app can. Which one applies is
# decided by catalogpilot.router, not by matching phrases here: the phrase lists
# that used to live at this spot were rewritten one wording at a time until it
# was clear no list would ever be finished.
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


def about_app_reply(model_name: str | None = None) -> str:
    """What CatalogPilot is, naming the configured model when it is known."""
    if model_name:
        return _ABOUT_APP + _ABOUT_MODEL.format(model=model_name) + _WHAT_TO_ASK
    return _ABOUT_APP + _WHAT_TO_ASK
```

Restore `greeting_reply` to its single job:

```python
def greeting_reply(question: str) -> str | None:
    """A short reply for small talk, or None if this needs classifying.

    Matched on the whole message rather than a prefix: "hi, which tables feed
    orders?" is a question with a greeting attached, and answering it with
    hello would be worse than the search this avoids. Everything that is not
    small talk goes to the router.
    """
    cleaned = " ".join(question.replace("'", "").replace("’", "").split())
    cleaned = cleaned.strip("?!.,").lower()
    return GREETING_REPLY if cleaned in _GREETINGS else None
```

Remove the now-unused `import datetime` from `catalogpilot/agent.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: PASS — every test green, `tests/test_router.py` included

- [ ] **Step 5: Commit**

```bash
git add catalogpilot/agent.py tests/test_agent.py
git commit -m "Say what the app is without searching for it"
```

---

### Task 3: The Gemini call behind the router

**Files:**
- Modify: `catalogpilot/agent.py` — add `_gemini_generator` and `classify_with_gemini`
- Test: `tests/test_agent.py`

**Interfaces:**
- Consumes: `classify`, `Intent`, `CATALOG` from `catalogpilot.router`; `Config` from `catalogpilot.config`.
- Produces: `classify_with_gemini(question: str, config: Config) -> Intent`; `_gemini_generator(config: Config) -> Callable[[str], str]`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_agent.py`:

```python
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
```

Add to the import block at the top of `tests/test_agent.py`:

```python
from catalogpilot.agent import classify_with_gemini
from catalogpilot.config import Config
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/Scripts/python.exe -m pytest tests/test_agent.py -k Gemini -q`
Expected: FAIL — `ImportError: cannot import name 'classify_with_gemini' from 'catalogpilot.agent'`

- [ ] **Step 3: Write minimal implementation**

Add to `catalogpilot/agent.py`, below `about_app_reply`:

```python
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
```

Add to the imports at the top of `catalogpilot/agent.py` (extend the existing `typing` import rather than adding a second one):

```python
from typing import Callable

from catalogpilot.config import Config
from catalogpilot.router import CATALOG, Intent, classify
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: PASS — all tests green

- [ ] **Step 5: Commit**

```bash
git add catalogpilot/agent.py tests/test_agent.py
git commit -m "Hand the router a real model call"
```

---

### Task 4: Dispatch in the UI

**Files:**
- Modify: `app.py` — the import block at lines 19-28, and the small-talk branch in `ask()` at roughly lines 365-373
- Test: manual, in the running app

**Interfaces:**
- Consumes: `greeting_reply`, `about_app_reply`, `OFF_TOPIC_REPLY`, `classify_with_gemini` from `catalogpilot.agent`; `ABOUT_APP`, `OFF_TOPIC` from `catalogpilot.router`.
- Produces: nothing further.

- [ ] **Step 1: Update the imports**

In `app.py`:

```python
from catalogpilot.agent import (
    OFF_TOPIC_REPLY,
    CatalogPilot,
    CatalogPilotError,
    WriteBackError,
    about_app_reply,
    check_question,
    classify_with_gemini,
    greeting_reply,
    new_insight_title,
)
from catalogpilot.router import ABOUT_APP, OFF_TOPIC
```

- [ ] **Step 2: Replace the small-talk branch with the dispatch**

In `ask()`, replace the `greeting_reply(...)` block with:

```python
    # Small talk is answered here, without a model call. Sending "hi" to the
    # agent cost a wildcard search of the whole catalog and an answer quoting
    # an unrelated URN.
    hello = greeting_reply(question)
    if hello is not None:
        st.session_state.history.append({"role": "assistant", "text": hello})
        st.rerun()

    # Everything else is classified before the catalog is touched. "who are
    # you" used to cost a search that matched a GDPR glossary term, and "whats
    # the date" a wildcard read of five datasets. If the classifier fails, it
    # answers "catalog" and the question takes the path it always did.
    with st.spinner("Reading the question…"):
        intent = classify_with_gemini(question, CONFIG)

    if intent == ABOUT_APP:
        st.session_state.history.append(
            {"role": "assistant", "text": about_app_reply(CONFIG.gemini_model)}
        )
        st.rerun()

    if intent == OFF_TOPIC:
        st.session_state.history.append({"role": "assistant", "text": OFF_TOPIC_REPLY})
        st.rerun()
```

- [ ] **Step 3: Run the whole suite**

Run: `./.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: PASS — all tests green

- [ ] **Step 4: Restart the app and check by hand**

Run: `./.venv/Scripts/streamlit.exe run app.py --server.port 8501 --server.headless true`

Confirm the Evidence panel shows **no catalog calls** for the first three:

| Question | Expected |
|---|---|
| "who are you" | app card naming CatalogPilot, DataHub, and `gemini-3.5-flash-lite` |
| "which model are you using" | the same app card |
| "whats date today" | the off-topic line, pointing at lineage/ownership/PII |
| "hi" | the greeting, instantly, no spinner |
| "Which tables feed the orders fact table, and who owns them?" | the normal answer, with its catalog calls listed |

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "Route the question before charging the catalog for it"
```

---

### Task 5: Tell the reader the router exists

**Files:**
- Modify: `README.md` — the file-tree block near line 213
- Test: none

**Interfaces:**
- Consumes: nothing.
- Produces: nothing.

- [ ] **Step 1: Add `router.py` to the file listing**

Next to the `skills_loader.py` line in the file-tree block:

```
  router.py          # classifies a question before any catalog call is spent
```

- [ ] **Step 2: Add two sentences on the routing step**

Directly after that block:

```markdown
Every question is classified first — catalog, about the app, or off topic — so
questions the catalog cannot answer never spend a search. The classifier fails
open: if it errors, or the free tier throttles it, the question goes to the
catalog exactly as it would have before.
```

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "Say that the router is there"
```

---

## Self-Review

**Spec coverage:**

| Spec section | Task |
|---|---|
| §3 `router.py`, `classify`, injected `generate`, fail-open | Task 1 |
| §3 `agent.py`: delete phrase lists, `about_app_reply`, `OFF_TOPIC_REPLY` | Task 2 |
| §3 `agent.py`: `classify_with_gemini`, `temperature=0`, `max_output_tokens=8` | Task 3 |
| §3 `app.py` dispatch | Task 4 |
| §3 `skills_loader.py` unchanged | No task — deliberate |
| §4 date answer dropped | Task 2 (`CLOCK_REPLY` deleted), Task 4 (checked by hand) |
| §5 error-handling table | Task 1 (`TestFailingOpen`), Task 3 (client build failure) |
| §6 testing | Tasks 1–3 |
| §7 cost | Task 1 keeps the prompt short; no separate task |

**Placeholders:** none — every code step carries its code.

**Type consistency:** `Intent`, `CATALOG`, `ABOUT_APP`, `OFF_TOPIC`, `classify`, `build_prompt`, `about_app_reply`, `OFF_TOPIC_REPLY`, `classify_with_gemini`, `_gemini_generator` are spelled identically wherever they appear. `about_app_reply` takes one optional positional `model_name`; Task 4 calls it positionally, which matches.

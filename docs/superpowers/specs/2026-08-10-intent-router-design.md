# Intent routing — Design Spec

**Date:** 2026-08-10
**Extends:** `2026-08-07-catalogpilot-gemini-design.md`
**Status:** proposed, awaiting review

---

## 1. The defect

Every question takes one path: `question → agent → catalog tools`. The agent's
only reflex is to search, so a question with no catalog subject still spends a
wildcard search and several model calls before it can say it has nothing.

Three live examples, all found by a person typing into the running app:

| Question | What happened |
|---|---|
| "who are you" | `search(query="who are you")` matched an unrelated GDPR glossary term; the answer said the catalog holds no entity describing who it is. |
| "which model are you using" | `search(query="model", entity_type=dataset)` returned dbt models named `order_details` and `order_history`, then a paragraph explaining they were not the answer. |
| "whats date today" | `search(query="*", sort_by=lastOperationTime)` read five datasets, then explained that the date is not a metadata query. |

Each was patched with a string match — an exact-phrase set, then a set of
regular expressions, then a second set for the clock. Every patch held until
the next wording. Three instances of one defect, hidden three times.

**Root cause: there is no routing layer.** Nothing decides what kind of
question arrived before the catalog is charged for it. The phrase lists are a
symptom of that gap, not a fix for it, and they cannot cover an open set of
phrasings in an open set of languages.

## 2. What this changes

One classification step in front of the agent, and the phrase lists deleted.

```
question
  |
  v
[exact greeting set]  -- "hi", "thanks" --> canned hello        (0 model calls)
  |
  v
[router: one small model call]
  |-- about_app --> app card, naming the configured model       (0 catalog calls)
  |-- off_topic --> one line: what it answers from, what to ask (0 catalog calls)
  `-- catalog   --> the agent and its tools, unchanged
```

## 3. Components

### `catalogpilot/router.py` (new)

```python
Intent = Literal["catalog", "about_app", "off_topic"]

def classify(question: str, *, generate: Callable[[str], str]) -> Intent
```

`generate` is injected — the caller supplies the Gemini call — so the router is
tested offline against a fake, and the module imports without `google.genai`.

The prompt is short by design: what CatalogPilot is, the three labels with one
example each, and an instruction to answer with a single word. `temperature=0`,
`max_output_tokens=8`. Cost is roughly 150 input and 1 output token per turn.

**Fails open.** An unparseable reply, an exception, or a timeout returns
`"catalog"`. A router that breaks degrades to today's behavior; it never stands
between a person and a real catalog question. The alternative — failing to
`off_topic` — would refuse legitimate questions whenever the free tier
throttles, which is the worse failure by a wide margin.

The Gemini call itself lives in `agent.py`, next to the existing client
construction, so the classification logic stays pure.

### `catalogpilot/agent.py` (changed)

- Delete `_META_PATTERNS`, `_CLOCK_PATTERNS`, `CLOCK_REPLY` and the widened
  `greeting_reply` signature. `greeting_reply(question)` returns to its single
  job: the exact small-talk set, answered at zero cost.
- Keep `about_app_reply(model_name=None)` — the app card, naming the configured
  model when it is known, saying nothing about a model when it is not.
- Add `OFF_TOPIC_REPLY` — one sentence naming what it answers from and what to
  ask instead.
- Add a thin `classify_with_gemini(question, config)` that supplies `generate`
  to the router.

### `catalogpilot/skills_loader.py` (unchanged from current state)

The instruction rule added earlier — *if the question is not about the catalog,
do not search* — stays. It is defense in depth for anything the router labels
`catalog` that turns out not to be, which is exactly what fail-open produces.

### `app.py` (changed)

`ask()` dispatches on the intent instead of calling `greeting_reply` with three
arguments. The catalog path is untouched: same spinner, same live tool trace,
same write-back.

## 4. What is deliberately dropped

**The date answer.** "Today is Monday, 10 August 2026" requires a clock
special-case, which is the same disease as the phrase lists. The date becomes
`off_topic` and gets the one-line reply. Reinstate only as an explicit,
argued-for exception.

## 5. Error handling

| Failure | Behavior |
|---|---|
| Router call raises, times out, or is rate-limited | `catalog` — today's path, with the instruction rule as backstop |
| Router returns an unknown word | `catalog`, same reasoning |
| Router returns a label wrapped in prose | Parsed by looking for the label; `catalog` if ambiguous |
| Gemini unconfigured | Unchanged — `load_config()` already stops the app with a readable error |

## 6. Testing

Offline, with an injected `generate`:

- each label round-trips: `catalog`, `about_app`, `off_topic`
- garbage output → `catalog`
- raising generator → `catalog`
- label embedded in prose → parsed
- the prompt names all three labels, so a prompt edit cannot silently drop one

Dispatch:

- `about_app` reply names CatalogPilot, DataHub, and the configured model
- `about_app` reply says nothing about a model when none is configured
- `off_topic` reply names what to ask instead
- greetings still answer with zero calls

The existing 91 tests stay green. The phrase-list tests are converted rather
than deleted: the questions they cover — "who are you", "which model are you
using", "whats date today", and the catalog lookalikes "who owns customers",
"which dbt models do we have", "who built the orders fact table" — become the
router's fixture table, asserted against the classifier instead of a regex.

## 7. Cost

One extra call per question: ~150 tokens in, 1 out, on `gemini-3.5-flash-lite`.
Against the free tier's per-minute limits that is noise next to a catalog turn,
which is four model calls carrying tool results. Latency is roughly 0.3–0.5s,
paid once, before the spinner the app already shows.

Greetings never reach the router, so the cheapest input stays free.

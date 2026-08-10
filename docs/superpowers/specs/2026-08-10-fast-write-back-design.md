# Fast write-back — Design Spec

**Date:** 2026-08-10
**Extends:** `2026-08-07-catalogpilot-gemini-design.md`, `2026-08-10-intent-router-design.md`
**Status:** approved

---

## 1. The problem

Saving an answer back into DataHub takes **60.8 seconds**, measured against the running
instance. The turn makes one `save_document` call and nothing else, so almost all of that
time is the model reading an instruction it does not need: five DataHub Skills workflows,
83k characters, ~20k tokens, re-sent before it is allowed to call a single tool.

It also matters beyond speed. The demo video is one continuous take under three minutes,
and a 61-second spinner is a third of the runtime spent watching nothing.

## 2. The change

`save_insight()` runs on its own runner and its own session:

- **Instruction:** one short paragraph — call `save_document` exactly once with the title
  and content given, do not ask for confirmation, reply with one sentence. None of the
  search, lineage, enrich or quality workflows, because saving uses none of them.
- **Tools:** `save_document` alone. A runner that cannot search cannot wander off into one.
- **Session:** separate from the chat session, so the answer body — which can be long — is
  not appended to the conversation that every later question has to carry.

`CatalogPilot.__init__` takes `save_runner` and `save_session_id`. Both default to `None`,
in which case saving uses the main runner exactly as it does today. That keeps every
existing test valid without rewriting its fixtures.

## 3. What does not change

The write-back's honesty checks are the point of that method and stay exactly as they are:

- `WriteBackError` when no `save_document` call appears in the stream
- `WriteBackError` when the call happened but the result reports `success: False`
- the same messages, including the trailing-punctuation fix on DataHub's text

## 4. Testing

- The existing save tests pass unchanged, which is the evidence that the fallback works.
- A new test asserts the save turn goes to `save_runner` when one is supplied, and that the
  chat runner receives nothing.
- A new test asserts the save runner is given `save_document` and no other tool.
- Measured before and after against the live instance: 60.8s is the baseline to beat.

## 5. Risk

This changes the write-back path on submission day. The mitigation is that the failure
modes are already covered by tests, the fallback keeps the old behaviour one argument away,
and the change is measured live before it is committed. If the measurement does not
improve, revert rather than ship a change that only adds a moving part.

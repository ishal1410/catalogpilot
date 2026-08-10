# 🧭 CatalogPilot

**Ask your data catalog anything. Get an answer grounded in real lineage, ownership and governance metadata, then write that answer back into the catalog.**

Built for [Build with DataHub: The Agent Hackathon](https://datahub.devpost.com/).
**Challenge category: #1, Agents That Do Real Work.**

CatalogPilot costs nothing to run: Google's Gemini free tier as the model, and DataHub
either as a free Cloud trial or as DataHub Core in Docker on your own machine. No API bill
either way.

Self-hosting keeps the catalog itself on your laptop, but be clear about what that does and
does not mean: the metadata the agent reads — URNs, schema fields, owners, tags — is sent to
Google's Gemini API as part of the model conversation, because that is how tool results
reach a hosted model. The store is local; the reasoning is not.

---

## What it does

Ask a question in plain English:

> *"If the raw orders table breaks tomorrow, which dashboards go down?"*

CatalogPilot searches the catalog, traces downstream lineage across Snowflake, Looker,
PowerBI and Tableau, reads ownership and governance tags, and answers in prose, naming
every asset with its URN so you can go look. Then one click saves the question and answer
back into DataHub as a knowledge document, where the next person to ask finds it.

Read → reason → act.

**Answers are evidence-backed by construction.** Every reply shows the catalog tools the
agent actually called, with their arguments. And write-back is *verified, not trusted*: if
the model claims it saved a document but never called `save_document`, CatalogPilot reports
a failure rather than a success.

**An answer that never touched the catalog is not shown.** This is not a hypothetical. The
first live run of this project answered "which tables feed the orders fact table?" with no
tool calls at all, and got it right, because the demo catalog is a *published* dataset the
model had seen. A right answer with no evidence is still the wrong behaviour: there is
nothing to show the user, and nothing that would change when their catalog changes. So an
answer produced without consulting the catalog is challenged once, and reported rather than
presented if the second attempt also comes back empty-handed. Grounding is required of the
conversation rather than of every turn, so a follow-up ("and who owns it?") can still rest
on what the earlier turns looked up.

**The agent can add knowledge, and nothing else.** The Agent Context Kit exposes twelve
mutation tools; CatalogPilot filters that down to one, `save_document`. It cannot remove
owners, tags, domains or glossary terms, because it has no need to and because catalog text
is untrusted input reaching a model that holds write tools. A prompt-injection attempt tops
out at an unwanted document rather than stripped governance metadata. Every run is also
bounded by `max_llm_calls`, well below ADK's default of 500, so a confused agent cannot loop
through your free-tier quota.

## How it uses DataHub

| DataHub component | How CatalogPilot uses it |
|---|---|
| **Agent Context Kit** | `build_google_adk_tools(...)` is the agent's entire tool layer: search, entities, schema fields, lineage and queries, plus `save_document` for write-back. |
| **DataHub Skills** | `skills_loader.py` reads the `SKILL.md` files published in [`datahub-project/datahub-skills`](https://github.com/datahub-project/datahub-skills) and folds five of them — `using-datahub`, `datahub-search`, `datahub-lineage`, `datahub-enrich`, `datahub-quality` — into the agent's system instruction, one per group of tools it actually holds, so it follows DataHub's own prescribed workflows instead of invented ones. Skills are installed, never vendored. Two things are rewritten first: sections describing tools this agent does not have (the `datahub` CLI, Claude Code sub-agents) are stripped, because an agent told to run `datahub search list-filters` will try and fail; and slash-command references such as ``Use `/datahub-enrich` `` are retargeted at the folded-in workflow, because this agent has eleven ADK functions and no command palette. |
| **DataHub Core** | The catalog itself. Developed and demonstrated against a local `datahub docker quickstart` instance loaded with the `showcase-ecommerce` datapack — DataHub's own "rich e-commerce demo with 1049 entities across Snowflake, Looker, PowerBI, Tableau, including lineage, governance, glossary, domains, and data products". Measured against the running instance: 1,219 searchable entities, among them 67 datasets, 23 data flows, 23 data jobs, 12 charts, 3 dashboards, 14 containers, 12 users, 10 glossary terms, 6 domains and 5 data products. Runs against a DataHub Cloud tenant too; only `DATAHUB_GMS_URL` differs. |

## Tech

Python 3.10+ · [Google ADK](https://google.github.io/adk-docs/) agent on **Gemini 3.5 Flash Lite**
(free tier) · `datahub-agent-context` · Streamlit UI · pytest.

---

## Setup

Everything below is free. No credit card, at any step.

### 1. Get a DataHub

CatalogPilot works against **either** a DataHub Cloud tenant or a local DataHub Core
instance. Pick whichever suits you. The app is identical either way.

**Option A: DataHub Cloud free trial** (nothing to download):

Sign up at <https://datahub.com/free-trial/>. You get a tenant at
`https://<your-tenant>.acryl.io`, preloaded with sample data.

**Option B: local DataHub Core** (no signup, never expires):

Requires Docker with ~8 GB RAM and ~13 GB of disk. The six images measured 12.3 GB pulled.

```bash
pip install acryl-datahub
datahub docker quickstart
datahub datapack load showcase-ecommerce
```

The UI is then at <http://localhost:9002> (`datahub` / `datahub`), and GMS, the endpoint
CatalogPilot talks to, at <http://localhost:8080>.

<details>
<summary><b>If the quickstart hangs, or the datapack fails to load</b></summary>

Three things went wrong setting this up, none of them CatalogPilot's doing:

- **Containers stay in `Created` forever.** Something else on the machine already owns a
  port DataHub wants, most often a local MySQL on 3306. `datahub docker quickstart` takes
  a `--mysql-port`, but it was ignored in the version tested (`acryl-datahub` 1.6.0.6
  driving a v1.7.0 quickstart): the regenerated compose file still published 3306. Editing
  `published:` under the `mysql` service in `~/.datahub/quickstart/docker-compose.yml` and
  bringing it up with `docker compose` directly works. Nothing needs host access to
  DataHub's MySQL. GMS reaches it as `mysql:3306` on the internal network.
- **`datapack load` fails with `Did not find a registered class for c`.** A Windows bug in
  DataHub's file source: it runs the path through `urlparse`, so `C:\Users\...` parses as
  URI scheme `c`. Ingesting from *inside* the download directory with a bare relative
  filename gives an empty scheme, which defaults to `file`.
- **`422 Unknown aspect ...` on about half the records.** The published datapack carries
  Cloud-only aspects (`entityInferenceMetadata`, `usageFeatures`, `assertionsSummary` and
  others) that Core rejects, and because the REST sink batches, one unknown aspect fails
  every record batched with it. Stripping those aspect names before ingesting loads the
  pack completely; no entities are lost, only Cloud-only feature metadata Core cannot
  render anyway.

</details>

### 2. Get the two credentials

- **DataHub token:** in the DataHub UI, **Settings → Access Tokens → Generate new token**.
- **Gemini API key:** <https://aistudio.google.com/apikey>. The free tier needs no billing
  account.

### 3. Configure and run

```bash
git clone <this repo> && cd catalogpilot
pip install -r requirements.txt

cp .env.example .env          # then fill in GOOGLE_API_KEY and DATAHUB_GMS_TOKEN

# Installs DataHub's published agent workflows. Optional. Without it the agent
# falls back to a built-in instruction, but this is what makes it follow
# DataHub's own prescribed search and lineage workflows:
npx skills add datahub-project/datahub-skills

streamlit run app.py
```

The app opens at <http://localhost:8501>. If either credential is missing, CatalogPilot
says exactly which one and where to get it, rather than failing at the first tool call.

### Run the tests

```bash
pip install pytest pytest-asyncio
pytest
```

The suite runs against a fake tool layer: no network, no model calls, no DataHub required.

---

## Demo questions

These three are wired to the sidebar and exercise different parts of the catalog:

1. **"Which tables feed the orders fact table, and who owns them?"** for upstream lineage + ownership
2. **"What sensitive or PII-tagged columns exist in the customer domain?"** for search with `tag:` filters, glossary terms, schema fields
3. **"If the raw orders table breaks tomorrow, which dashboards go down?"** for downstream lineage from Snowflake into Looker, PowerBI and Tableau

Real transcripts of all three, the answer text and the tool calls that produced it exactly
as captured from a live run, are in [`examples/`](examples/).

## Choosing a model

`GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`, and the "lite" matters more than the
version number. On the free tier the full flash models are capped at **20 requests per
day**, and a single multi-hop catalog question can spend six of them; the lite models are
capped on *input tokens per minute* instead, a window that clears on its own. CatalogPilot
retries a throttled request up to three times, waiting the delay the API reports, so the
per-minute limit is usually invisible.

Two things drive that token cost, and both are resent on every turn of a tool-calling loop:
the instruction (~8k tokens after stripping) and the eleven tool schemas (~10k tokens).
That is why `max_llm_calls` is 6: each additional turn costs more than the one before it.

Also note that `gemini-2.5-flash`, the model named in DataHub's own Google ADK guide, now
returns 404 for newly created API keys.

## Known limitations

- **Saving the same question twice creates two documents.** `save_document` only accepts a
  `urn` for a document that already exists, so making the write idempotent means finding
  the existing document first. Every phrasing of that instruction that read as deliberation
  ("look for an existing document, and if you find one...") made the agent stop and ask for
  confirmation instead of saving at all. Its own tool description tells it to confirm
  before writing. A save button that reliably saves was worth more than one that sometimes
  does nothing.
- **Thoroughness costs time.** Folding all five relevant DataHub Skills into the instruction
  made the agent reach further — the PII question now goes down to `list_schema_fields`
  rather than stopping at `get_entities` — and roughly doubled the wait for it, from 44 to
  87 seconds on `gemini-3.5-flash-lite`. Lineage questions stay near 20 seconds, impact
  questions near 45. The instruction is 83k characters, which is the price of following
  DataHub's published workflows verbatim rather than paraphrasing them.

  Saving does not pay that price. It runs on a second runner holding a four-line
  instruction and the `save_document` tool alone, on its own session, because a turn that
  makes one tool call has no use for five workflows — and because the answer body would
  otherwise sit in the chat history for every later question to carry. Measured against the
  running instance, the same save went from 60.8 seconds to 7.4.

## Why this is useful

Impact analysis is a question data teams actually get paged about, and answering it by hand
means clicking through lineage graphs across four platforms. The answer also tends to be
re-derived from scratch every time, by whoever is on call. CatalogPilot answers it in one
question and then *puts the answer back in the catalog*, so the work compounds instead of
evaporating.

Being able to run it against a self-hosted catalog matters here too. A catalog is a map of
exactly the data an organisation is most careful about, and pointing an agent at it without
shipping schemas, column names and PII tags anywhere is the difference between a demo and
something a governance team would actually allow. CatalogPilot supports both: the same code
talks to a Cloud tenant or to DataHub Core on a laptop, and the tool restrictions above hold
in both cases.

## Project layout

```
catalogpilot/
  config.py          # env loading + fail-fast validation
  router.py          # classifies a question before any catalog call is spent
  skills_loader.py   # composes the system instruction from installed DataHub Skills
  agent.py           # the ADK agent: answer(), save_insight(), verified write-back
app.py               # Streamlit chat UI
tests/               # pytest suite against a fake tool layer
docs/                # design spec
examples/            # sample outputs
```

Every question is classified first — catalog, about the app, or off topic — so
questions the catalog cannot answer never spend a search. The classifier fails
open: if it errors, or the free tier throttles it, the question goes to the
catalog exactly as it would have before.

## Prior code disclosure

CatalogPilot was written during the hackathon submission window (August 2026). No files were
reused from earlier projects. What carried over is general knowledge only: familiarity with
agent tool-calling patterns and Python project layout.

## License

[Apache 2.0](LICENSE).

# CatalogPilot — Design Spec (revision 2)

**Date:** 2026-08-07
**Supersedes:** `2026-08-02-catalogpilot-design.md`
**Hackathon:** Build with DataHub: The Agent Hackathon (Devpost)
**Deadline:** 2026-08-10, 5:00 PM EDT (21:00 UTC). No edits after submission.
**Category (exactly one):** #1 — "Agents That Do Real Work"
**Goal:** win the $3,000 category prize. Each submission is eligible for one prize maximum.

---

## 1. Why this revision exists

The Aug 2 spec was written before the official rules, the MCP server source, and the
DataHub agent guides were read end to end. Four of its assumptions were wrong or have
been overtaken:

| Aug 2 assumption | Verified reality (source) |
|---|---|
| Judges need a deployed, hosted app URL | A public repo with clear setup instructions is an accepted Project URL (organizer update, Aug 6). Hosted demo is welcome, not required. **Deployment cut.** |
| DataHub Cloud trial as the backend | Self-hosted MCP/agent access "works with any DataHub instance — both DataHub Core and DataHub Cloud" (MCP feature guide). Local Docker quickstart removes trial-expiry risk during the Aug 17–31 judging window. |
| Anthropic SDK + `anthropic.lib.tools.mcp` tool-runner | Budget is **zero**. Anthropic API is out. Backend is now the **Gemini API free tier** (no billing account required). The Anthropic tool-runner is unusable with Gemini. |
| Hand-rolled MCP client loop | DataHub ships an official Google path: `datahub-agent-context[google-adk]` → `build_google_adk_tools(client, include_mutations=True)` → ADK `Agent(model="gemini-2.5-flash", tools=tools)`. Roughly ten lines replace the entire hand-rolled loop. |

Also corrected: `find_sql_context` and `draft_sql_for_tables` **do** exist (feature guide);
`save_document` is **not** hidden by the empty-catalog middleware (`DOCUMENT_TOOL_NAMES =
frozenset({"search_documents", "grep_documents"})`); and mutation tools **do** work against
DataHub Core — `save_document` and `add_tags` both carry `@min_version(cloud="0.3.16",
oss="1.4.0")`, and Core-only-exclusion would require `oss=None`.

## 2. Summary

CatalogPilot is a chat agent over a DataHub catalog. A user asks a plain-English question —
*"if the orders table breaks tomorrow, which dashboards go down?"* — and the agent searches
the catalog, traverses lineage across platforms, reads schemas, ownership and governance
tags, answers in prose, and can **write the insight back** into DataHub. Read → reason → act.

Everything runs locally and for free: DataHub Core in Docker, Gemini's free tier as the
model. No API bill, no cloud tenant, no trial clock.

## 3. Goals and non-goals

**Success criteria:**
- Agent answers the three scripted demo questions correctly against the real datapack.
- One write-back action completes end to end and is visible in the DataHub UI.
- Demo video under 3 minutes, publicly playable without sign-in.
- Public repo, Apache-2.0 `LICENSE` at root, one-command setup, passing tests.

**Non-goals (YAGNI):**
- No hosted deployment. No multi-user or auth. No custom ingestion — the datapack is enough.
- No SQL execution against a warehouse. Metadata Q&A only.
- No second LLM provider. No second MCP transport unless day 3 has slack.

## 4. Architecture

```
Streamlit chat UI (app.py)
      │  question  /  "save this insight"
      ▼
Agent core (agent.py)
   Google ADK Agent, model gemini-2.5-flash (free tier)
   tools = build_google_adk_tools(DataHubClient.from_env(), include_mutations=True)
   system instruction seeded from installed DataHub SKILL.md workflows
      ▼  datahub-agent-context  (Agent Context Kit)
DataHub Core — docker quickstart, GMS http://localhost:8080, UI http://localhost:9002
   + showcase-ecommerce datapack (~1,050 entities: Snowflake, Looker, PowerBI, Tableau,
     with lineage, glossary terms, domains, data products, ownership)
```

**Components** — each has one job, a defined interface, and is testable alone:

| File | Does | Depends on |
|---|---|---|
| `config.py` | Load and validate env; fail fast naming the missing variable | — |
| `skills_loader.py` | Read installed DataHub `SKILL.md` files, compose the system instruction; fall back to a built-in prompt if absent | filesystem |
| `agent.py` | Build the ADK agent, expose `answer(question)` and `save_insight(title, body)` | `google-adk`, `datahub-agent-context` |
| `app.py` | Streamlit chat; renders answers; "Save as DataHub insight" button | the above, `streamlit` |
| `tests/` | pytest against a fake tool layer — no network, no model calls | `pytest` |

## 5. Qualifying components

The rules require DataHub **plus at least one** of: MCP Server, Agent Context Kit, DataHub
Skills, Analytics Agent. CatalogPilot uses two, with a third if time allows:

- **Agent Context Kit** — `datahub-agent-context[google-adk]` is the entire tool layer.
- **DataHub Skills** — `npx skills add datahub-project/datahub-skills` installs the real
  skills; `skills_loader.py` folds `using-datahub`, `datahub-search` and `datahub-lineage`
  into the agent's system instruction so it follows DataHub's own prescribed workflows
  rather than invented ones. The repo is Apache-2.0, so installing (not vendoring) keeps
  attribution clean.
- **MCP Server** *(stretch, day 3 only)* — ADK's `McpToolset` pointed at local GMS as an
  alternate transport behind a config switch.

## 6. Write-back, and why it is the *only* write

After any answer the user can save it, via `save_document` — verified available on Core with
mutations enabled.

The Agent Context Kit's mutation set contains twelve tools, including `remove_owners`,
`remove_tags`, `remove_domains`, `remove_glossary_terms` and `remove_structured_properties`.
CatalogPilot needs exactly one of them, so `select_tools()` keeps every read tool plus
`ALLOWED_MUTATION_TOOLS = {"save_document"}` and drops the rest before the model ever sees
them.

This is a security boundary, not tidiness. The agent reads dataset descriptions, glossary
terms and documents — text that anyone with catalog access can write — and feeds it to a
model holding write tools. That is a prompt-injection path. Filtering the tool list caps the
worst case at "an unwanted document was created" instead of "governance metadata was
stripped off production assets". The allowed set is defined positively, so a destructive tool
added in a future kit release is excluded by default rather than silently granted.

An earlier draft of this spec named `update_description` and `add_tags` as write-back
fallbacks. Those are deliberately no longer reachable.

## 7. Demo questions

Scripted against showcase-ecommerce, each exercising different tools:

1. **"Which tables feed `<fct table>`, and who owns them?"** — upstream lineage + ownership.
2. **"What sensitive or PII-tagged columns exist in the customer domain?"** — search with
   `tag:` filter + glossary terms + schema fields.
3. **"If `<upstream table>` breaks tomorrow, which dashboards go down?"** — downstream
   lineage from Snowflake into Looker, PowerBI and Tableau.

Question 3 leads the video: impact analysis is what data teams actually get paged about, and
the answer crosses four platforms — visibly beyond what a schema browser can do.

## 8. Error handling

- Tool or network failure: surfaced to the agent as a tool error; user sees a clean message,
  never a stack trace.
- Tool loop bounded so the agent cannot spin.
- Missing or invalid config: fail fast at startup naming the variable; the app still loads
  and shows the notice.
- Gemini free-tier rate limit (429): caught and shown as "rate limited, wait and retry" —
  the answer already on screen is never lost.
- Write-back failure: reported without discarding the answer.

## 9. Testing

pytest against a fake tool layer — no network, no model calls:
- `answer()` dispatches tools and assembles a final answer (happy path);
- tool error produces a graceful message, no exception escapes;
- iteration cap respected;
- `save_insight` calls the write tool with the expected payload;
- `config.py` raises a named, actionable error per missing variable;
- `skills_loader.py` degrades to the fallback prompt when skills are absent.

Manual: the three demo questions verified against the live local instance before recording.

## 10. Configuration

`.env` (git-ignored), `.env.example` committed:

- `GOOGLE_API_KEY` — Gemini API key from aistudio.google.com (free tier, no billing account)
- `DATAHUB_GMS_URL` — `http://localhost:8080`
- `DATAHUB_GMS_TOKEN` — personal access token from the DataHub UI
- `GEMINI_MODEL` — default `gemini-2.5-flash`

## 11. Requirements → where satisfied

| Requirement | Where |
|---|---|
| Uses DataHub + ≥1 qualifying component | Agent Context Kit + DataHub Skills (§5) |
| Public repo, **Apache-2.0 `LICENSE` file at root**, detected by GitHub | `LICENSE`, 11,358 bytes, verbatim — done |
| Project URL judges can test | Public repo + one-command setup in README |
| Text description: what it does, how it uses DataHub, tech | README + Devpost description |
| Demo video < 3 min, public, plays without sign-in | YouTube unlisted-public; verified in an incognito window |
| Exactly one category selected | Category 1 |
| Newly created in the submission window; reuse disclosed | Repo authored Aug 2026, inside Jul 6 – Aug 10; README discloses no reused files |
| `examples/` sample outputs (bonus) | Saved answers + write-back screenshots |
| OSS contribution to DataHub (bonus) | New skill PR'd to `datahub-project/datahub-skills` |
| All materials in English | Yes |

## 12. Judging criteria → how we score

| Criterion (equally weighted) | Our answer |
|---|---|
| Meaningful use of DataHub | Two qualifying components; lineage, glossary, domains and ownership all drive real answers |
| Technical execution | End-to-end read → reason → write loop, tested, graceful failure paths |
| Originality | Runs fully local and free — catalog metadata never leaves the machine, a real concern for governance teams |
| Real-world usefulness | Cross-platform impact analysis is a genuine on-call question |
| Submission quality | Scripted video, honest README, worked examples |
| Bonus: OSS contribution | Upstream skill PR |

## 13. Risks

- **Local model/tool-calling quality.** Gemini free tier on multi-hop tool chains is
  unproven for us. Mitigation: `gemini-2.5-flash` per DataHub's own guide, temperature 0,
  strengthened instruction, and demo questions verified before recording.
- **Free-tier rate limits.** Unknown until the key exists; limits are visible only in the
  AI Studio dashboard. Mitigation: check the dashboard on day 1, keep demo runs few.
- **Docker install and image pull time on Windows.** Mitigation: start it first; build and
  test everything else against the fake tool layer meanwhile.
- **`datahub datapack` is officially experimental.** Mitigation: if it fails, fall back to
  the CLI sample-data ingestion recipe.
- **Time.** Three days, not eight.

## 14. Build order

1. **Day 0 (Aug 7, tonight):** Devpost registration; `LICENSE` (done); repo scaffold; config;
   fake-tool-layer tests. User installs Docker Desktop and gets a Gemini key.
2. **Day 1 (Aug 8):** `datahub docker quickstart` + datapack load + PAT; `agent.py` answering
   one question in a terminal; skills installed and folded into the instruction.
3. **Day 2 (Aug 9):** Streamlit chat; three demo questions verified; write-back end to end;
   `examples/`; README. Swag raffle entry closes 06:59 UTC Aug 10.
4. **Day 3 (Aug 10):** record and publish video; upstream skill PR; Devpost form submitted
   with buffer before 5:00 PM EDT.

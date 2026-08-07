# CatalogPilot — Design Spec (SUPERSEDED)

> **⚠️ This document is superseded by
> [`2026-08-07-catalogpilot-gemini-design.md`](2026-08-07-catalogpilot-gemini-design.md)
> and is kept only as a record of how the design changed.**
>
> It does **not** describe what CatalogPilot does. Four of its assumptions were
> overtaken once the official rules and the DataHub sources were read in full:
> the Anthropic SDK agent loop (the project now uses the Gemini free tier via
> DataHub's Agent Context Kit), the DataHub Cloud trial (now local DataHub Core
> in Docker), the hosted Streamlit deployment (not required — a public repo with
> setup instructions is an accepted Project URL), and the hand-rolled MCP client
> loop (replaced by `build_google_adk_tools`).
>
> Read the revision-2 spec instead.

**Date:** 2026-08-02
**Project:** CatalogPilot — an AI agent over a DataHub catalog
**Hackathon:** Build with DataHub: The Agent Hackathon (Devpost)
**Deadline:** 2026-08-10, 5:00 PM EDT
**Track:** #1 — "Agents That Do Real Work"

---

## 1. Summary

CatalogPilot is a chat agent that answers plain-English questions about a DataHub
data catalog and can **write insights back** into the catalog. A user asks
something like *"Which tables feed `fct_users` and who owns them?"*; Claude uses
the **DataHub MCP Server** tools (server run locally against the DataHub Cloud
trial — see §4) to search assets, traverse lineage, and read schemas, then
answers in prose. On request it saves the answer back to DataHub as a knowledge
document via `save_document`. Read → reason → act.

This directly matches Track 1's description: agents that use DataHub's MCP Server
to "understand data connections, take action, and write results back."

## 2. Goals & non-goals

**Goal (confirmed with user):** competitive prize submission (targeting a $3,000
track win or better), not merely a minimal entry.

**Success criteria:**
- Agent answers ≥3 distinct catalog questions correctly against real DataHub sample data.
- Agent performs one write-back action (save insight to DataHub) end to end.
- Clean sub-3-minute demo video showing the full loop.
- Public repo, Apache-2.0, one-command run, passing tests.

**Non-goals (explicit YAGNI):**
- No custom metadata ingestion — use DataHub Cloud trial's built-in sample data.
- No auth/multi-user — single-user demo app.
- No self-hosted DataHub or self-hosted MCP server — use the hosted endpoint.
- No SQL execution against real warehouses — metadata/catalog Q&A only.
- No features beyond: search + lineage + schema Q&A, and one write-back action.

## 3. Hackathon requirements → how we meet them

| Requirement (from official rules/challenge) | How CatalogPilot satisfies it |
|---|---|
| Use DataHub platform **+ ≥1 of** MCP Server / Agent Context Kit / DataHub Skills / Analytics Agent | Uses the **DataHub MCP Server** (hosted endpoint) as the agent's entire tool layer. |
| Newly created during submission window; disclose reused code | New repo, authored Aug 2026. README discloses: no files reused from prior projects; only general patterns (Anthropic SDK wiring) carried over as knowledge. |
| Public repo with **visible Apache-2.0 license** | `LICENSE` (Apache-2.0) at repo root; badge/reference at top of README. |
| Working project URL for judges to test | Local Streamlit app run via one command (README); optional public deploy only if the hosted MCP endpoint permits writes. Demo video is the primary evidence (see §8). |
| Text description + demo video **< 3 min** (YouTube/Vimeo) | README write-up + scripted demo video. |
| Judging: DataHub use · execution · originality · usefulness · submission quality · (bonus) OSS contribution | MCP-centered (use), tested end-to-end (execution), write-back loop (originality), catalog Q&A is a real data-team pain (usefulness), polished README+video (quality). |

## 4. Architecture

```
Streamlit chat UI  (app.py)
        │  user question / "save insight" action
        ▼
Agent core  (mcp_agent.py)
   Claude tool-runner loop  (anthropic Python SDK + anthropic.lib.tools.mcp)
   model: claude-opus-5, effort: low, tool-loop capped
        │  MCP tools (stdio)
        ▼
DataHub MCP server  (run LOCALLY via `uvx mcp-server-datahub`,
   TOOLS_IS_MUTATION_ENABLED=true  →  read + write tools guaranteed)
        │  points at ↓  (DATAHUB_GMS_URL + DATAHUB_GMS_TOKEN)
        ▼
DataHub Cloud instance  (trial, built-in sample data — no local Docker)
```

**Two run modes (one code path, transport chosen by config):**

- **Local mode (full features — repo + demo video):** MCP server run locally via
  `uvx mcp-server-datahub` (stdio), `TOOLS_IS_MUTATION_ENABLED=true` → read **and**
  `save_document` write tools guaranteed (we set the flag ourselves; not dependent
  on trial defaults). It's a thin Python proxy — *not* self-hosting DataHub.
- **Deployed mode (judges' "working URL" — read-only):** the same app deployed
  (Streamlit Community Cloud) pointed at DataHub Cloud's **hosted MCP HTTP
  endpoint** (`https://<tenant>.acryl.io/integrations/ai/mcp/?token=<token>`),
  read tools only. Satisfies the required, testable Project URL; write-back is
  shown in the video from local mode.

`mcp_agent.py` selects transport from config (stdio vs streamable-HTTP); the MCP
Python client and Anthropic MCP helpers support both, so this is a config switch,
not two implementations. DataHub itself always stays on Cloud (no Docker).
Verified: GMS at `https://<tenant>.acryl.io` with a personal access token.

**Design for isolation** — two focused units plus config:

- **`mcp_agent.py`** — owns the Claude ↔ MCP loop.
  - *Does:* connect to the DataHub MCP server, expose its tools to Claude via the
    Anthropic MCP helpers, run the tool-use loop, return a final text answer;
    expose a `save_insight(title, body)` path that calls the MCP write/document tool.
  - *Used by:* `app.py`, tests.
  - *Depends on:* `anthropic`, `anthropic.lib.tools.mcp` + MCP client, env config.
- **`app.py`** — Streamlit chat UI.
  - *Does:* render chat history, take input, call the agent, render answers, offer
    a "Save as DataHub insight" button after an answer.
  - *Used by:* the end user / judges.
  - *Depends on:* `mcp_agent.py`, `streamlit`.
- **`config.py`** — load + validate env (`ANTHROPIC_API_KEY`,
  `DATAHUB_MCP_URL`, `DATAHUB_MCP_TOKEN`). Fail fast with a clear message.

## 5. Agent tools & write-back

Tools are provided by the **DataHub MCP server** (not hand-written), verified
against the official tool list. Claude selects and chains them in the tool-runner
loop. Relevant tools:

- **Read:** `search`, `get_entities`, `list_schema_fields`, `get_lineage`,
  `get_lineage_paths_between`, `search_documents` (plus SQL-context tools we won't
  feature: `draft_sql_for_tables`, `find_sql_context`).
- **Write:** `save_document` (saves a standalone insight/note to DataHub's
  knowledge base) — requires `TOOLS_IS_MUTATION_ENABLED=true` (set locally, §4).

We do not need every tool; Claude will use whichever the question requires.

**Write-back action:** after producing an answer, the user can click "Save as
DataHub insight." The agent calls the MCP document/save tool to persist a titled
insight (the Q + the synthesized A) into DataHub's knowledge base. This is the
"take action / write results back" that distinguishes CatalogPilot from a
read-only chatbot.

## 6. Data flow (one turn)

1. User submits a question in the Streamlit chat.
2. `app.py` calls `mcp_agent.answer(question)`.
3. Agent runs the Claude tool-runner loop; Claude issues MCP tool calls (search →
   lineage → schema as needed), each executed against the hosted DataHub MCP server.
4. Loop ends when Claude produces a final text answer (or hits the iteration cap).
5. UI renders the answer + a "Save as DataHub insight" button.
6. If clicked, `mcp_agent.save_insight(...)` calls the MCP save tool; UI confirms.

## 7. Error handling

- **MCP/network failure or tool error:** the tool result is surfaced to Claude as
  an error; the agent returns a clean "couldn't reach the catalog / couldn't find
  that" message. No stack traces to the user, no crash.
- **Tool loop bound:** cap iterations (~6) so the agent cannot spin indefinitely.
- **Missing/invalid config:** `config.py` fails fast at startup with an actionable
  message naming the missing env var. App still loads and shows the notice.
- **Write-back failure:** UI shows "couldn't save insight" without losing the answer.

## 8. Known risks & mitigations

- **Write access (RESOLVED):** `save_document` needs `TOOLS_IS_MUTATION_ENABLED=true`.
  By running the MCP server locally we set this flag ourselves, so write-back does
  not depend on the trial's hosted-endpoint defaults.
- **Trial expiry before judging (Aug 17–31):** a live public URL may lapse when the
  free trial ends, and the demo runs locally anyway. *Mitigation:* the mandatory
  demo video carries the full live loop (primary scored artifact); README gives
  judges a one-command path to run CatalogPilot against their own DataHub Cloud
  trial. Refresh the trial before judging if feasible.
- **DataHub Cloud trial gating:** verified self-serve ("instance in minutes,"
  sample data included). If signup is unexpectedly gated, fall back to local
  Docker quickstart (WSL2 is already present; Docker install becomes day-0 work).
- **MCP tool arg shapes:** exact tool *input schemas* are confirmed at the day-0
  spike (connect + list tools + one call each). Tool *names* are already verified
  (§5); only argument details need a live check.

## 9. Testing

- **pytest** unit tests with a **mocked MCP client**:
  - agent dispatches tool calls and assembles a final answer (happy path);
  - tool error → graceful error message (no exception escapes);
  - iteration cap respected;
  - `save_insight` calls the save tool with the expected payload.
- Manual: 3 scripted demo questions verified against the live trial before recording.

## 10. Configuration

`.env` (git-ignored) with `.env.example` committed:
- `ANTHROPIC_API_KEY`
- `MCP_TRANSPORT` — `stdio` (local, full features) or `http` (deployed, read-only)
- `DATAHUB_GMS_URL` — DataHub Cloud trial URL (`https://<tenant>.acryl.io`) [stdio mode]
- `DATAHUB_GMS_TOKEN` — personal access token from Cloud settings
- `TOOLS_IS_MUTATION_ENABLED=true` — passed to the local MCP server so `save_document` works [stdio mode]
- `DATAHUB_MCP_HTTP_URL` — hosted MCP endpoint `.../integrations/ai/mcp/?token=<token>` [http mode]

Prereq (stdio mode): `uv`/`uvx` installed (`pip install uv`) to launch `mcp-server-datahub`.

## 11. Submission deliverables (checklist)

- [ ] **Register/"Join Hackathon"** on Devpost (account + join) — do this first
- [ ] Public GitHub repo
- [ ] `LICENSE` = **Apache-2.0**, visible at top of the repo page + referenced in README
- [ ] **Working Project URL** — deployed read-mode app judges can test (required component)
- [ ] One-command **local** run documented (full write-back mode)
- [ ] README (English): what it is, **named Track (1)**, setup, demo questions, reused-code disclosure
- [ ] Demo video **< 3 min** (YouTube/Vimeo), shows it running on the device, scripted:
      problem → 3 questions → write-back. **No copyrighted music/trademarks.**
- [ ] `examples/` folder with sample outputs (bonus)
- [ ] All materials in **English**
- [ ] Devpost submission form completed before **Aug 10, 5:00 PM EDT** (no edits after)

## 12. Build order (fits the 8-day runway)

1. Day 0: **Register/Join on Devpost**; DataHub Cloud trial signup + PAT;
   `pip install uv`; launch `uvx mcp-server-datahub` against the trial GMS with
   mutation on; connect + list tools + one call each (spike confirms arg schemas).
2. Day 1–2: `mcp_agent.py` — Claude tool-runner over the MCP client (stdio); one
   question answered in a terminal. Transport selectable (stdio/http) via config.
3. Day 2–3: `app.py` Streamlit chat; 3 demo questions working.
4. Day 3: `save_document` write-back action end to end (local mode).
5. Day 4: pytest suite; error handling; freeze features.
6. Day 5: **deploy read-mode** (Streamlit Cloud → hosted MCP HTTP endpoint) =
   judges' testable URL; README + Apache-2.0 + `examples/`.
7. Day 6: record < 3 min demo video (local mode, shows write-back).
8. Day 7: Devpost write-up + submit. Day 8 (Aug 10): buffer only.

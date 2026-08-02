# CatalogPilot — Design Spec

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
the DataHub **hosted MCP Server** tools to search assets, traverse lineage, and
read schemas, then answers in prose. On request it saves the answer back to
DataHub as a knowledge document. Read → reason → act.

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
| Working project URL for judges to test | Deployed Streamlit app URL (see §8 risk on trial expiry). |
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
        │  MCP tool calls
        ▼
DataHub Cloud HOSTED MCP endpoint  (URL + token from trial)
        │
DataHub Cloud instance  (trial, built-in sample data)
```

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

Tools are provided by the **DataHub MCP server** (not hand-written). Expected
surface (confirm exact names at build time against the live server): asset
search, lineage traversal, schema/dataset inspection, and a save/document tool
for the knowledge base. Claude selects and chains them within the tool-runner
loop.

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

- **Trial expiry before judging (Aug 17–31):** the deployed URL may lapse when the
  free trial ends. *Mitigation:* the mandatory demo video carries the full live
  loop (primary scored artifact); README gives judges a one-command path to run
  CatalogPilot against their own DataHub Cloud trial. Extend/refresh the trial if
  possible before judging opens.
- **Exact MCP tool names/shapes unknown until connected:** *Mitigation:* first
  build step is a spike that connects and lists the live server's tools; the agent
  code binds to whatever the server actually exposes (no hard-coded assumptions).
- **DataHub Cloud trial gating:** verified self-serve ("instance in minutes,"
  sample data included). If signup is unexpectedly gated, fall back to local
  Docker quickstart (WSL2 is already present; Docker install becomes day-0 work).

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
- `DATAHUB_MCP_URL` (hosted MCP endpoint)
- `DATAHUB_MCP_TOKEN`

## 11. Submission deliverables (checklist)

- [ ] Public GitHub repo
- [ ] `LICENSE` = Apache-2.0, referenced at top of README
- [ ] Deployed Streamlit URL (+ local run instructions)
- [ ] README: what it is, setup (one command), demo questions, reused-code disclosure
- [ ] Demo video < 3 min (YouTube/Vimeo), scripted: problem → 3 questions → write-back
- [ ] `examples/` folder with sample outputs (bonus)
- [ ] Devpost submission form completed before Aug 10, 5:00 PM EDT

## 12. Build order (fits the 8-day runway)

1. Day 0–1: DataHub Cloud trial signup; connect + list live MCP tools (spike).
2. Day 1–2: `mcp_agent.py` — Claude tool-runner over MCP; one question answered in a terminal.
3. Day 2–3: `app.py` Streamlit chat; 3 demo questions working.
4. Day 3: write-back action end to end.
5. Day 4: pytest suite; error handling; freeze features.
6. Day 5: deploy (Streamlit Community Cloud); README + Apache-2.0 + `examples/`.
7. Day 6: record < 3 min demo video.
8. Day 7: Devpost write-up + submit. Day 8 (Aug 10): buffer only.

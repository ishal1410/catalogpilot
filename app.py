"""CatalogPilot — Streamlit chat UI.

Run with:  streamlit run app.py

The UI does three things beyond rendering chat: it shows the catalog tools the
agent actually called (evidence the answer came from DataHub, not from the
model's priors), it offers a one-click write-back of any answer, and it turns
configuration and quota failures into readable messages instead of tracebacks.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import streamlit as st

from catalogpilot.agent import (
    CatalogPilot,
    CatalogPilotError,
    WriteBackError,
    new_insight_title,
)
from catalogpilot.config import ConfigError, load_config
from catalogpilot.skills_loader import build_instruction, find_skills_root

PROJECT_ROOT = Path(__file__).parent

DEMO_QUESTIONS = [
    "Which tables feed the orders fact table, and who owns them?",
    "What sensitive or PII-tagged columns exist in the customer domain?",
    "If the raw orders table breaks tomorrow, which dashboards go down?",
]

st.set_page_config(page_title="CatalogPilot", page_icon="🧭", layout="wide")

# Answers are full of URNs, and a URN is long: a table of them is wider than any
# column Streamlit will give it, and the default is to clip the overflow — so the
# identifier the user needs in order to go and look at the asset is the exact
# thing that gets cut off. Let wide tables and code blocks scroll instead.
st.markdown(
    """
    <style>
      [data-testid="stMarkdownContainer"] table {
        display: block;
        overflow-x: auto;
        white-space: nowrap;
        max-width: 100%;
      }
      [data-testid="stMarkdownContainer"] pre {
        overflow-x: auto;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_event_loop() -> asyncio.AbstractEventLoop:
    """One long-lived loop for the session.

    The ADK runner and its MCP-style tool sessions must be driven from the same
    loop that created them, so a fresh asyncio.run() per turn would break them.
    """
    if "loop" not in st.session_state:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        st.session_state.loop = loop
    return st.session_state.loop


def get_pilot() -> CatalogPilot:
    """Build the agent once and reuse it, so chat history carries across turns."""
    if "pilot" not in st.session_state:
        config = load_config()
        instruction = build_instruction(PROJECT_ROOT)
        st.session_state.pilot = get_event_loop().run_until_complete(
            CatalogPilot.create(config, instruction)
        )
    return st.session_state.pilot


def render_tool_calls(tool_calls) -> None:
    if not tool_calls:
        return
    names = ", ".join(f"`{call.name}`" for call in tool_calls)
    with st.expander(f"Catalog tools called ({len(tool_calls)}): {names}"):
        for call in tool_calls:
            st.markdown(f"**{call.name}**")
            st.json(call.args, expanded=False)


def ask(question: str) -> None:
    st.session_state.history.append({"role": "user", "text": question})
    # A question is several model calls plus catalog round-trips, and on a
    # throttled free tier the retries can push that into minutes. Without a
    # spinner the page simply sits there looking broken, so say what is
    # happening and why it might take a while.
    try:
        with st.spinner(
            "Searching the catalog and tracing lineage… "
            "(the free tier limits tokens per minute, so this can pause)"
        ):
            answer = get_event_loop().run_until_complete(get_pilot().answer(question))
    except CatalogPilotError as error:
        st.session_state.history.append({"role": "error", "text": str(error)})
        return
    st.session_state.history.append(
        {
            "role": "assistant",
            "text": answer.text,
            "tool_calls": answer.tool_calls,
            "question": question,
        }
    )


def save(entry: dict) -> None:
    """Write an answer back to DataHub.

    Called from the main script flow rather than from a button's `on_click`.
    A callback runs before the page is rebuilt, so anything it draws — the
    spinner, and the success or error message that tells the user whether
    their catalog was actually written to — has nowhere to appear.
    """
    title = new_insight_title(entry["question"])
    body = f"**Question**\n\n{entry['question']}\n\n**Answer**\n\n{entry['text']}"
    try:
        with st.spinner(f"Saving “{title}” to DataHub…"):
            get_event_loop().run_until_complete(get_pilot().save_insight(title, body))
    except (WriteBackError, CatalogPilotError) as error:
        st.error(str(error))
        return
    st.success(f"Saved to DataHub as “{title}”. Open http://localhost:9002 to see it.")


st.title("🧭 CatalogPilot")
st.caption(
    "Ask your DataHub catalog anything — lineage, ownership, PII, impact. "
    "Runs on a local DataHub and Gemini's free tier: no cloud tenant, no API bill."
)

if find_skills_root(PROJECT_ROOT) is None:
    st.info(
        "Running with the built-in instruction. For DataHub's own published "
        "workflows, run `npx skills add datahub-project/datahub-skills`.",
        icon="💡",
    )

st.session_state.setdefault("history", [])

try:
    load_config()
except ConfigError as error:
    st.error(str(error))
    st.stop()

with st.sidebar:
    st.subheader("Try one")
    for question in DEMO_QUESTIONS:
        if st.button(question, use_container_width=True):
            ask(question)

for index, entry in enumerate(st.session_state.history):
    if entry["role"] == "error":
        st.error(entry["text"])
        continue
    with st.chat_message(entry["role"]):
        st.markdown(entry["text"])
        if entry["role"] == "assistant":
            render_tool_calls(entry.get("tool_calls", ()))
            # Only answers that came from the catalog are worth writing back —
            # offering to save a refusal would put "I could not answer that"
            # into the knowledge base as an insight.
            if entry.get("tool_calls"):
                if st.button("💾 Save as DataHub insight", key=f"save-{index}"):
                    save(entry)

if prompt := st.chat_input("Ask about your catalog…"):
    ask(prompt)
    st.rerun()

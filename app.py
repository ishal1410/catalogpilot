"""CatalogPilot — Streamlit chat UI.

Run with:  streamlit run app.py

The UI does three things beyond rendering chat: it shows the catalog tools the
agent actually called (evidence the answer came from DataHub, not from the
model's priors), it offers a one-click write-back of any answer, and it turns
configuration and quota failures into readable messages instead of tracebacks.
"""

from __future__ import annotations

import asyncio
from html import escape
from pathlib import Path

import streamlit as st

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
from catalogpilot.config import ConfigError, load_config
from catalogpilot.router import ABOUT_APP, OFF_TOPIC
from catalogpilot.skills_loader import build_instruction, find_skills_root

PROJECT_ROOT = Path(__file__).parent

DEMO_QUESTIONS = [
    "Which tables feed the orders fact table, and who owns them?",
    "What sensitive or PII-tagged columns exist in the customer domain?",
    "If the raw orders table breaks tomorrow, which dashboards go down?",
]

st.set_page_config(
    page_title="CatalogPilot",
    page_icon="🧭",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# The palette carries meaning rather than mood: violet is upstream, teal is
# downstream, matching the direction of the lineage the agent traces. Ink on cool
# paper keeps long URNs legible, which is the one thing this interface cannot
# afford to make hard to read.
#
# Wide tables and code blocks scroll rather than clip, because a URN is longer
# than any column Streamlit will give it, and truncating one hides the exact
# identifier the user needs in order to go and look at the asset.
st.markdown(
    """
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap');

      :root {
        --ink: #101619;
        --slate: #5B6870;
        --paper: #F6F7F5;
        --surface: #FFFFFF;
        --rule: #DCE0DA;
        --upstream: #6B4FD8;
        --downstream: #0E8C86;
        /* The container is the measure. Streamlit sizes the chat input to the
           block container, so anything narrower leaves the input floating in a
           different column from the text above it. */
        --measure: 100%;
      }

      [data-testid="stAppViewContainer"], [data-testid="stHeader"] { background: var(--paper); }
      [data-testid="stBottomBlockContainer"], [data-testid="stBottom"] > div { background: var(--paper); }
      /* Streamlit renames this container between versions; match every spelling
         so the reading column stays a column and not a full-width sprawl. */
      /* Constrain the reading column, but leave the top padding alone: Streamlit
         sizes it to clear its own fixed header, and overriding it hid the
         masthead behind that header on narrow viewports. */
      /* Wide, because the content is wide: answers are tables of URNs, and at
         760px they scrolled while 350px of margin sat empty on either side.
         Prose keeps its own narrower measure below, so only the data spreads. */
      [data-testid="stMainBlockContainer"], .stMainBlockContainer, .block-container {
        max-width: 1120px; padding-left: 2rem; padding-right: 2rem;
      }
      /* The chat box lives in its own container with its own width. Left alone
         it sits in a different column from everything above it. */
      [data-testid="stBottomBlockContainer"] {
        max-width: 1120px; padding-left: 2rem; padding-right: 2rem;
      }

      html, body, [data-testid="stAppViewContainer"] {
        font-family: 'IBM Plex Sans', system-ui, sans-serif;
        color: var(--ink);
      }

      /* Masthead: an instrument's label plate, not a hero banner. */
      .cp-mast { display: flex; align-items: baseline; gap: .75rem; flex-wrap: wrap; }
      .cp-name {
        font-family: 'Bricolage Grotesque', system-ui, sans-serif;
        font-weight: 700; font-size: 2.15rem; letter-spacing: -.03em; line-height: 1;
      }
      .cp-role {
        font-family: 'IBM Plex Mono', monospace; font-size: .74rem; letter-spacing: .14em;
        text-transform: uppercase; color: var(--slate);
      }
      /* One measure for everything in the reading column. Three different widths
         on one screen is the fastest way to make a layout look accidental. */
      /* Structure spans the column; prose does not. A line of text 1,100px
         wide is roughly 130 characters, which is unreadable however much room
         the screen has. */
      .cp-rule, .cp-wire, .cp-empty { max-width: var(--measure); }
      /* Only the running paragraph is held back. The step rows are a table of
         labels, not prose, so capping them left a ragged right edge against the
         buttons directly below. */
      .cp-lede { max-width: 74ch; }
      .cp-lede { color: var(--slate); font-size: .96rem; margin: .7rem 0 .6rem; }
      .cp-rule { height: 1px; background: var(--rule); margin: 0 0 .55rem; }
      .cp-wire {
        font-family: 'IBM Plex Mono', monospace; font-size: .72rem; color: var(--slate);
        display: flex; gap: .5rem; align-items: center; flex-wrap: wrap;
      }
      .cp-dot {
        width: 6px; height: 6px; border-radius: 50%; background: var(--downstream);
        display: inline-block;
      }

      /* Signature: the tool calls as a trace rail. They are an ordered sequence,
         so they are numbered and joined by a line; the order is the argument. */
      .trace { margin: .35rem 0 .2rem; }
      .trace-head {
        font-family: 'IBM Plex Mono', monospace; font-size: .7rem; letter-spacing: .13em;
        text-transform: uppercase; color: var(--slate); margin-bottom: .6rem;
      }
      .trace-list { list-style: none; margin: 0; padding: 0 0 0 1.15rem; position: relative; }
      .trace-list::before {
        content: ""; position: absolute; left: 5px; top: .45rem; bottom: .45rem;
        width: 1px; background: linear-gradient(var(--upstream), var(--downstream));
      }
      .hop { position: relative; padding: 0 0 .7rem 0; }
      .hop:last-child { padding-bottom: 0; }
      .hop-n {
        position: absolute; left: -1.2rem; top: .1rem; width: 13px; height: 13px;
        border-radius: 50%; background: var(--surface); border: 1px solid var(--upstream);
        font-family: 'IBM Plex Mono', monospace; font-size: .62rem; color: var(--upstream);
        display: flex; align-items: center; justify-content: center; line-height: 1;
      }
      .hop-tool {
        font-family: 'IBM Plex Mono', monospace; font-size: .86rem; font-weight: 500;
        color: var(--ink);
      }
      .hop-args { display: flex; flex-wrap: wrap; gap: .3rem; margin-top: .28rem; }
      .arg {
        font-family: 'IBM Plex Mono', monospace; font-size: .72rem; line-height: 1.5;
        border: 1px solid var(--rule); border-radius: 2px; background: var(--surface);
        padding: .1rem .38rem; max-width: 100%;
        /* A URN wraps rather than scrolling inside its own chip. Scrolling hid
           the end of the identifier behind a clip with no affordance, and the
           identifier is the thing the reader actually needs. */
        white-space: normal; overflow-wrap: anywhere;
      }
      .arg b { color: var(--downstream); font-weight: 500; }
      /* Without a separator the chip reads "max_hops2"; the colon makes the
         key/value boundary legible at this size. */
      .arg b::after { content: ":"; opacity: .5; margin-right: .32rem; }

      [data-testid="stChatMessage"] {
        background: var(--surface); border: 1px solid var(--rule); border-radius: 3px;
        /* Answers contain wide tables, and without a gutter they run flush into
           the card border, which reads as content escaping its container. */
        padding-right: 1rem;
      }
      /* The model writes its own headings. Left at Streamlit's defaults an
         answer's "### Ownership Summary" renders near the size of the product
         name itself, so a section of one reply outranks the whole page. Pulled
         back below the masthead and given the display face, which is the only
         other place it appears. */
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h1,
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h2,
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h3,
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h4 {
        font-family: 'Bricolage Grotesque', system-ui, sans-serif;
        font-weight: 600; letter-spacing: -.01em; color: var(--ink);
        margin: 1.1rem 0 .45rem; padding: 0;
      }
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h1 { font-size: 1.2rem; }
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h2 { font-size: 1.1rem; }
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h3,
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] h4 { font-size: 1rem; }
      /* Streamlit ships a red avatar for the reader and an orange one for the
         agent, which belong to no palette on this page. Quiet outlines instead,
         with the agent marked in the upstream violet. */
      [data-testid="stChatMessageAvatarUser"],
      [data-testid="stChatMessageAvatarAssistant"] {
        background: var(--surface) !important; border: 1px solid var(--rule);
        color: var(--slate) !important;
      }
      [data-testid="stChatMessageAvatarAssistant"] {
        border-color: var(--upstream); color: var(--upstream) !important;
      }
      /* The table scrolls as a whole and cells stay on one line. Letting cells
         wrap sounds kinder but a URN column takes all the width and squeezes
         the rest to a few characters, so "orders" comes out stacked as o-r-d-e-r-s.
         The scrollbar is always visible so a wide table reads as scrollable
         rather than cut off. */
      [data-testid="stMarkdownContainer"] table {
        display: block; overflow-x: auto; max-width: 100%;
        font-family: 'IBM Plex Mono', monospace; font-size: .78rem;
        scrollbar-width: thin; scrollbar-color: var(--rule) transparent;
      }
      [data-testid="stMarkdownContainer"] td,
      [data-testid="stMarkdownContainer"] th {
        white-space: nowrap; vertical-align: top;
      }
      [data-testid="stMarkdownContainer"] pre { overflow-x: auto; }
      [data-testid="stMarkdownContainer"] code {
        font-family: 'IBM Plex Mono', monospace; font-size: .82em;
      }

      [data-testid="stSidebar"] { background: var(--surface); border-right: 1px solid var(--rule); }
      [data-testid="stSidebar"] h3 {
        font-family: 'IBM Plex Mono', monospace; font-size: .72rem; letter-spacing: .13em;
        text-transform: uppercase; color: var(--slate); font-weight: 500;
      }
      .stButton button {
        border-radius: 2px; border: 1px solid var(--rule); background: var(--surface);
        color: var(--ink); font-size: .88rem; line-height: 1.35;
        transition: border-color .12s ease, color .12s ease;
        /* Streamlit centres a full-width button's label in an inner flex box,
           so text-align alone leaves the questions floating mid-row while
           every other line on the page starts at the same left edge. */
        justify-content: flex-start; text-align: left; padding-left: .8rem;
      }
      /* The label sits in an inner flex div that centres it, so the button's
         own justify-content never reaches the text. */
      .stButton button > div,
      .stButton button div[data-testid="stMarkdownContainer"] {
        justify-content: flex-start; width: 100%; text-align: left;
      }
      .stButton button p { text-align: left; width: 100%; margin: 0; }
      .stButton button:hover { border-color: var(--upstream); color: var(--upstream); }
      .stButton button:focus-visible { outline: 2px solid var(--upstream); outline-offset: 2px; }

      .cp-try {
        font-family: 'IBM Plex Mono', monospace; font-size: .7rem; letter-spacing: .13em;
        text-transform: uppercase; color: var(--slate); margin: 1.6rem 0 .5rem;
      }

      /* Live progress while the agent works. Monospace because it names tools,
         quiet because it is scaffolding that disappears when the answer lands. */
      .cp-live {
        font-family: 'IBM Plex Mono', monospace; font-size: .78rem; color: var(--upstream);
        border-left: 2px solid var(--upstream); padding: .1rem 0 .1rem .6rem; margin: .2rem 0;
      }
      .cp-live code {
        font-family: 'IBM Plex Mono', monospace; background: none; color: var(--downstream);
      }

      /* The empty state is where most sessions start, so it says what the
         agent will do rather than leaving a void under the masthead. */
      .cp-empty { margin: 2.4rem 0 0; }
      .cp-empty-title {
        font-family: 'Bricolage Grotesque', system-ui, sans-serif;
        font-size: 1.15rem; font-weight: 500; letter-spacing: -.015em; margin-bottom: .9rem;
      }
      .cp-steps { list-style: none; margin: 0; padding: 0; }
      .cp-steps li {
        display: flex; gap: .7rem; padding: .42rem 0; color: var(--slate); font-size: .92rem;
        border-top: 1px solid var(--rule);
      }
      .cp-steps li:last-child { border-bottom: 1px solid var(--rule); }
      .cp-steps .k {
        font-family: 'IBM Plex Mono', monospace; font-size: .72rem; color: var(--upstream);
        min-width: 4.6rem; padding-top: .12rem;
      }

      @media (prefers-reduced-motion: reduce) {
        * { animation: none !important; transition: none !important; }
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
    """Draw the catalog calls as an ordered trace.

    These are the evidence the answer rests on, so they are shown rather than
    tucked away, and shown in order: the agent searches, reads what it found,
    then follows lineage. The sequence is the reasoning, so it is numbered and
    joined by a rail instead of being listed as unrelated JSON blobs.
    """
    if not tool_calls:
        return

    hops = []
    for index, call in enumerate(tool_calls, 1):
        args = "".join(
            f'<span class="arg"><b>{escape(str(key))}</b>{escape(_short(value))}</span>'
            for key, value in call.args.items()
        )
        hops.append(
            f'<li class="hop"><span class="hop-n">{index}</span>'
            f'<div class="hop-tool">{escape(call.name)}</div>'
            f'<div class="hop-args">{args}</div></li>'
        )

    plural = "call" if len(tool_calls) == 1 else "calls"
    st.markdown(
        f'<div class="trace"><div class="trace-head">'
        f"Evidence · {len(tool_calls)} catalog {plural}</div>"
        f'<ol class="trace-list">{"".join(hops)}</ol></div>',
        unsafe_allow_html=True,
    )


def _short(value, limit: int = 220) -> str:
    """A tool argument at a glance. Chips wrap, so a URN can be shown in full."""
    text = str(value)
    return text if len(text) <= limit else f"{text[:limit]}…"


def queue_question(question: str) -> None:
    """Record a question and hand it to the next run to answer.

    Answering takes between twenty and ninety seconds, and Streamlit stops the
    running script the moment any new input arrives. Answering inline therefore
    lost the answer to anyone who typed a second question while the first was
    still working: the question stayed in the history with nothing under it,
    permanently, because the line that appends the answer never ran.

    So this does the cheap part only — validate, record the question — and lets
    the rerun draw it. The next run disables the input, then answers. A question
    left pending by an interrupted run is still pending on the next one, so it
    gets answered rather than dropped.
    """
    problem = check_question(question)
    if problem is not None:
        st.session_state.history.append({"role": "error", "text": problem})
        return

    question = question.strip()
    st.session_state.history.append({"role": "user", "text": question})
    st.session_state.pending = question


def reply(entry: dict) -> None:
    """Record what came back, release the queue, and redraw.

    Clearing `pending` here rather than before the work means an interrupted
    run leaves the question queued, and the next run answers it.
    """
    st.session_state.history.append(entry)
    st.session_state.pending = None
    st.rerun()


def ask(question: str) -> None:
    # Small talk is answered here, without a model call. Sending "hi" to the
    # agent cost a wildcard search of the whole catalog and an answer quoting
    # an unrelated URN.
    hello = greeting_reply(question)
    if hello is not None:
        reply({"role": "assistant", "text": hello})

    # Everything else is classified before the catalog is touched. "who are
    # you" used to cost a search that matched a GDPR glossary term, and "whats
    # date today" a wildcard read of five datasets. The classifier fails open:
    # if it errors, or the free tier throttles it, the question takes the path
    # it always did.
    with st.spinner("Reading the question…"):
        intent = classify_with_gemini(question, CONFIG)

    if intent == ABOUT_APP:
        reply({"role": "assistant", "text": about_app_reply(CONFIG.gemini_model)})

    if intent == OFF_TOPIC:
        reply({"role": "assistant", "text": OFF_TOPIC_REPLY})
    # A question is several model calls plus catalog round-trips, and on a
    # throttled free tier the retries can push that into minutes. Without a
    # spinner the page simply sits there looking broken, so say what is
    # happening and why it might take a while.
    # An answer is four round-trips to the model, and the model is 91% of the
    # wait. Naming each catalog call as it happens is the only sign of life the
    # reader gets before the text lands; a bare spinner reads as a hang.
    live = st.empty()
    done: list[str] = []

    def note(tool_name: str) -> None:
        done.append(tool_name)
        steps = " → ".join(f"`{name}`" for name in done)
        live.markdown(f"<div class='cp-live'>{steps} …</div>", unsafe_allow_html=True)

    try:
        with st.spinner("Reading the catalog… (the free tier can pause mid-answer)"):
            answer = get_event_loop().run_until_complete(
                get_pilot().answer(question, on_progress=note)
            )
    except CatalogPilotError as error:
        live.empty()
        reply({"role": "error", "text": str(error)})
    live.empty()
    # Redraw from history so the progress line is replaced by the answer it was
    # standing in for.
    reply(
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
    entry["saved_as"] = title
    st.success(f"Saved to DataHub as “{title}”. Open http://localhost:9002 to see it.")


# Loaded before anything is drawn: the masthead reports which catalog and model
# this session is wired to, and a misconfigured run should say so instead of
# rendering a header for a connection it does not have.
try:
    CONFIG = load_config()
except ConfigError as error:
    st.error(str(error))
    st.stop()

st.markdown(
    '<div class="cp-mast"><span class="cp-name">CatalogPilot</span>'
    '<span class="cp-role">reads your catalog, writes back what it learns</span></div>'
    '<p class="cp-lede">Ask about lineage, ownership, PII or impact. Every answer '
    "shows the calls behind it, and goes back into DataHub when you keep it.</p>"
    '<div class="cp-rule"></div>',
    unsafe_allow_html=True,
)
st.markdown(
    f'<div class="cp-wire"><span class="cp-dot"></span>'
    f"<span>DataHub Core · {escape(CONFIG.gms_url)}</span>"
    f"<span>·</span><span>{escape(CONFIG.gemini_model)}</span></div>",
    unsafe_allow_html=True,
)

if find_skills_root(PROJECT_ROOT) is None:
    st.info(
        "Running with the built-in instruction. For DataHub's own published "
        "workflows, run `npx skills add datahub-project/datahub-skills`.",
        icon="💡",
    )

st.session_state.setdefault("history", [])

asked = None

# `asked` is consumed below, after the demo buttons have had their chance to set
# it. Consumed here, above them, a click set the variable in a run that had
# already passed the line reading it, and the question went nowhere: the three
# buttons on the start screen did nothing at all.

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
                # Saving twice writes two documents, and clicking twice is the
                # first thing anyone does when a button takes ten seconds. Once
                # an answer is saved, say so instead of offering it again.
                if entry.get("saved_as"):
                    st.caption(f"Saved to DataHub as “{entry['saved_as']}”.")
                elif st.button("Save as DataHub insight", key=f"save-{index}"):
                    save(entry)

if not st.session_state.history:
    st.markdown(
        '<div class="cp-empty">'
        '<div class="cp-empty-title">Ask something. Here is what happens next.</div>'
        '<ul class="cp-steps">'
        '<li><span class="k">searches</span><span>the catalog for the assets your '
        "question names</span></li>"
        '<li><span class="k">traces</span><span>lineage upstream or downstream, and '
        "reads owners and tags</span></li>"
        '<li><span class="k">answers</span><span>with every asset named by URN, and '
        "shows the calls it made</span></li>"
        '<li><span class="k">saves</span><span>the answer back into DataHub when you '
        "ask it to</span></li>"
        "</ul></div>",
        unsafe_allow_html=True,
    )
    # The questions sit here rather than in a sidebar. A 300px column holding
    # three buttons and 570px of nothing was a quarter of the screen spent on
    # air, and it put the way in somewhere other than where the reader looks.
    st.markdown('<div class="cp-try">Try one</div>', unsafe_allow_html=True)
    for question in DEMO_QUESTIONS:
        if st.button(question, key=f"demo-{question[:24]}", use_container_width=True):
            asked = question

if asked is not None:
    queue_question(asked)
    st.rerun()

pending = st.session_state.get("pending")

# Disabled while a question is in flight. Enabled, a second question stopped the
# run answering the first, and the first was left in the conversation with
# nothing under it — the append that would have answered it never ran.
if prompt := st.chat_input(
    "Answering…" if pending else "Ask about your catalog…",
    disabled=bool(pending),
):
    queue_question(prompt)
    st.rerun()

# Answered here, below the conversation: the question is already drawn from
# history, so the spinner and the live tool trace appear where the answer will.
if pending:
    ask(pending)

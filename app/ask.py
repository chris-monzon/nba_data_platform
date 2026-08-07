"""The "Ask" tab: natural-language questions against the gold layer.

Design: docs/GAP3_DESIGN_DECISIONS.md TS9/TS10/TS11.

Rendering is decided by the RESULT'S COLUMNS, not by the model. If shooter_x and shooter_y come
back, the rows go to the same court renderer the shot-map tab uses; otherwise a metric or a table.
The model never chooses a visualization, so there is no "picked the wrong chart" failure mode and
nothing extra to evaluate.

Refusals are rendered as first-class answers rather than errors. An agent that says "conference is
not recorded for any team in this dataset" is doing the right thing, and it should not look like
something broke.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

import court

# Streamlit puts app/ on sys.path; the agent package lives at the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.sql_agent import Agent  # noqa: E402

EXAMPLES = [
    "How many shots did Klay Thompson take?",
    "Show me where Klay Thompson shot from in the Christmas Day game against Cleveland",
    "Who leads the league in assists?",
    "Which player has the best three-point percentage, with at least 25 attempts?",
    "Where on the floor are we turning the ball over?",
]


@st.cache_resource(show_spinner=False)
def _agent() -> Agent:
    return Agent()


def _render_result(result) -> None:
    """Choose a rendering from the columns present. The model has no say in this."""
    df = pd.DataFrame(result.rows)
    if df.empty:
        st.info("The query ran but returned no rows.")
        return

    if {"shooter_x", "shooter_y"}.issubset(df.columns):
        if "shot_made_flag" not in df.columns:
            # The renderer colours by make/miss; without it, draw every shot the same.
            df = df.assign(shot_made_flag=True)
        left, right = st.columns([2, 1])
        with left:
            fig, ax = plt.subplots(figsize=(7, 7))
            court.plot_shots(df.dropna(subset=["shooter_x", "shooter_y"]), ax)
            st.pyplot(fig, use_container_width=True)
        with right:
            st.metric("Shots plotted", len(df))
            st.dataframe(df, use_container_width=True, height=320)
        return

    if df.shape == (1, 1):
        st.metric(df.columns[0].replace("_", " ").title(), df.iat[0, 0])
        return

    st.dataframe(df, use_container_width=True)


def render() -> None:
    st.caption(
        "Ask about shots, rebounds, fouls, turnovers, assists, blocks or steals across "
        "43 games from the 2015-16 season (2015-10-27 to 2016-01-23)."
    )

    question = st.text_input("Question", placeholder="How many shots did Klay Thompson take?")
    with st.expander("Example questions"):
        for i, example in enumerate(EXAMPLES):
            if st.button(example, key=f"ex{i}", use_container_width=True):
                question = example

    if not question:
        return

    retried = False
    with st.spinner("Writing SQL…"):
        try:
            agent = _agent()
            answer = agent.ask(question)
            # One retry on an execution failure, matching the eval's second pass. The measured
            # difference is large -- 12/15 of the eval's queries execute first time, 14/15 with a
            # retry -- and those are mechanical slips (a reserved word used as an alias, a stray
            # space in a column name) that the database error names precisely. Shipping the
            # single-shot path would hand users a failure the agent can fix itself.
            if answer.sql and answer.result and not answer.result.ok:
                retried = True
                answer = agent.ask(question, error=answer.result.message)
        except SystemExit as exc:  # missing API key
            st.error(str(exc))
            return

    # A refusal with no SQL is a complete answer, not a failure.
    if answer.refusal and not answer.sql:
        st.info(f"**I can't answer that.** {answer.refusal}")
        return

    if answer.result is None:
        st.warning("No query was produced.")
        return

    if not answer.result.ok:
        st.error(f"**Query blocked.** {answer.result.message}")
    else:
        _render_result(answer.result)
        if answer.result.truncated:
            st.warning(
                f"Showing the first {len(answer.result.rows):,} rows; the full result was larger."
            )
        # Both fields set: the answerable part was answered, and this names what it could not cover.
        if answer.refusal:
            st.info(f"**Note.** {answer.refusal}")

    if answer.sql:
        with st.expander("View generated SQL"):
            st.code(answer.sql, language="sql")
            caption = []
            if answer.result and answer.result.ok:
                caption.append(f"{answer.result.bytes_processed / 1e6:.1f} MB scanned")
            if retried:
                caption.append("second attempt — the first query errored and was corrected")
            if caption:
                st.caption(" · ".join(caption))

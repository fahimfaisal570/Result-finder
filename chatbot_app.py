"""
chatbot_app.py — CampusBot - your smart academic assistant (Streamlit).
Run with: streamlit run chatbot_app.py
"""
from __future__ import annotations

from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

import chatbot_engine as engine
import database as db
import ui_components as ui

st.set_page_config(
    page_title="CampusBot - your smart academic assistant",
    page_icon=":material/school:",
    layout="wide",
    initial_sidebar_state="expanded",
)
ui.inject_essential_ui()
# Neutralize teal code-pill boxes inside chat messages so replies look clean, not AI-generated.
st.markdown(
    """<style>
    [data-testid="stChatMessage"] code {
        background: transparent !important;
        color: inherit !important;
        border: none !important;
        padding: 0 !important;
        font-size: 0.92em !important;
    }
    </style>""",
    unsafe_allow_html=True,
)

STARTER_PROMPTS = [
    "Dataset overview",
    "Hardest CSE subjects",
    "Retake rates by department",
    "Compare FEC vs MEC CSE 09",
    "How many credits is CE-700 2nd semester?",
    "Predict graduation CGPA for 908 cse 09",
]


@st.cache_resource(show_spinner="Training local NLP intent model...")
def load_model() -> dict[str, Any]:
    return engine.train_and_evaluate()


@st.cache_data(ttl=300, show_spinner=False)
def load_stats() -> dict[str, Any]:
    return engine.get_dataset_stats()


@st.cache_data(ttl=300, show_spinner=False)
def load_allowed_profiles() -> dict[str, Any]:
    return engine.get_allowed_profiles()


def _render_chart(spec: dict[str, Any]) -> None:
    df = pd.DataFrame(spec.get("data", []))
    if df.empty:
        return
    ctype = spec.get("type")
    title = spec.get("title", "")
    x_col = spec.get("x")
    y_col = spec.get("y")
    color_col = spec.get("color")

    if ctype == "bar":
        chart = (
            alt.Chart(df, title=title)
            .mark_bar(color="#10b981", cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X(f"{x_col}:N", sort=None, title=x_col),
                y=alt.Y(f"{y_col}:Q", title=y_col),
                tooltip=list(df.columns),
            )
            .properties(height=260)
        )
    elif ctype == "grouped_bar":
        chart = (
            alt.Chart(df, title=title)
            .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
            .encode(
                x=alt.X(f"{x_col}:N", title=x_col),
                xOffset=alt.XOffset(f"{color_col}:N"),
                y=alt.Y(f"{y_col}:Q", title=y_col),
                color=alt.Color(
                    f"{color_col}:N",
                    scale=alt.Scale(range=["#10b981", "#06b6d4"]),
                ),
                tooltip=list(df.columns),
            )
            .properties(height=260)
        )
    elif ctype in ("line", "line_series"):
        enc: dict[str, Any] = {
            "x": alt.X(f"{x_col}:N", sort=None, title=x_col),
            "y": alt.Y(f"{y_col}:Q", title=y_col, scale=alt.Scale(domain=[0, 4])),
            "tooltip": list(df.columns),
        }
        if color_col and color_col in df.columns:
            enc["color"] = alt.Color(
                f"{color_col}:N",
                scale=alt.Scale(domain=["Actual", "Predicted"], range=["#10b981", "#f59e0b"]),
            )
            enc["strokeDash"] = alt.StrokeDash(
                f"{color_col}:N",
                scale=alt.Scale(domain=["Actual", "Predicted"], range=[[1, 0], [5, 4]]),
            )
        chart = (
            alt.Chart(df, title=title)
            .mark_line(point=True, strokeWidth=2.5, color="#10b981")
            .encode(**enc)
            .properties(height=260)
        )
    else:
        return

    st.altair_chart(chart, width="stretch")


def _render_assistant_response(resp: dict[str, Any], msg_idx: int | None = None) -> None:
    st.markdown(resp["answer_md"])

    metrics = resp.get("metrics") or []
    if metrics:
        cols = st.columns(len(metrics))
        for col, m in zip(cols, metrics):
            col.metric(m["label"], m["value"], m.get("delta"))

    if resp.get("chart"):
        _render_chart(resp["chart"])

    table = resp.get("table") or []
    if table:
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")

    # Manual picker when a student name/query matches multiple students
    if (
        msg_idx is not None
        and resp.get("intent") == "student_lookup"
        and len(table) > 1
        and {"Name", "Reg", "Batch"}.issubset(table[0].keys())
        and not any("•••" in str(r["Reg"]) for r in table)
    ):
        options = [
            f"{r['Name']} — Reg {r['Reg']} ({r['Batch']}, {r['College']}, CGPA {r['CGPA']:.2f})"
            for r in table
        ]
        c_sel, c_btn = st.columns([4, 1], vertical_alignment="bottom")
        selected = c_sel.selectbox(
            "Select a student to inspect",
            options=options,
            index=None,
            placeholder="Choose a student...",
            key=f"student_pick_{msg_idx}",
        )
        if c_btn.button("View", key=f"student_view_{msg_idx}", disabled=selected is None, width="stretch"):
            chosen = table[options.index(selected)]
            st.session_state["_queued_prompt"] = f"find student {chosen['Reg']} {chosen['Batch']}"
            st.rerun()


model_bundle = load_model()
stats = load_stats()
allowed_profiles = load_allowed_profiles()
profile_names = db.sort_profile_names(allowed_profiles.keys())

# --- Sidebar ---
with st.sidebar:
    st.markdown("### CampusBot")
    st.caption("Local NLP · SQLite + ML")
    st.divider()

    s1, s2 = st.columns(2)
    s1.metric("Profiles", f"{stats['profiles']}")
    s2.metric("Students", f"{stats['students']:,}")
    s3, s4 = st.columns(2)
    s3.metric("Grades", f"{stats['subject_grades']:,}")
    s4.metric("Research", f"{stats['research_clean']:,}")

    if stats["pending_grades"]:
        st.caption(f"Pending grade sheets: {len(stats['pending_grades'])} tracked")
    if stats["json_errors"]:
        for err in stats["json_errors"]:
            st.warning(err)

    st.divider()
    anonymized = st.toggle(
        "Anonymized Demo Mode",
        value=False,
        help="Masks student names and registration prefixes at the engine layer for safe classroom demos.",
    )
    scope_choice = st.selectbox(
        "Default Batch Scope (optional)",
        options=["Auto-detect"] + profile_names,
        index=0,
    )
    default_profile = None if scope_choice == "Auto-detect" else scope_choice

    if st.button("Clear Chat", width="stretch"):
        st.session_state.messages = []
        st.rerun()

# --- Main Tabs ---
st.markdown("## CampusBot - your smart academic assistant")
st.caption(
    "Local TF-IDF + LogisticRegression classifier · entity extraction · "
    "read-only SQLite analytics · ML GPA forecast"
)

tab_chat, tab_eval = st.tabs(["Chat", "Model Evaluation"])

if "messages" not in st.session_state:
    st.session_state.messages = []

with tab_chat:
    # Clickable starter chips for effortless live viva demos
    picked = st.pills(
        "Sample queries",
        options=STARTER_PROMPTS,
        selection_mode="single",
        key="starter_pill",
    )

    # Only the conversation area scrolls; header, tabs, chips, and input stay in place.
    chat_box = st.container(height=480, border=False)
    typed_prompt = st.chat_input(
        "Ask about results, GPAs, hardest subjects, retakes, credits, or pending exams..."
    )

    active_prompt = typed_prompt or st.session_state.pop("_queued_prompt", None)
    if not active_prompt and picked and picked != st.session_state.get("_last_pill"):
        active_prompt = picked
    st.session_state["_last_pill"] = picked

    with chat_box:
        if not st.session_state.messages and not active_prompt:
            with st.chat_message("assistant", avatar=":material/school:"):
                st.markdown(
                    "Ask about **hardest subjects**, **retake rates**, **campus comparisons**, "
                    "**course credits**, **GPA predictions**, **top performers**, or **pending exams** — "
                    "or ask **what can you do** / **how do you work**."
                )

        for idx, msg in enumerate(st.session_state.messages):
            avatar = ":material/person:" if msg["role"] == "user" else ":material/school:"
            with st.chat_message(msg["role"], avatar=avatar):
                if msg["role"] == "user":
                    st.markdown(msg["content"])
                else:
                    _render_assistant_response(msg["response"], msg_idx=idx)

        if active_prompt:
            st.session_state.messages.append({"role": "user", "content": active_prompt})
            with st.chat_message("user", avatar=":material/person:"):
                st.markdown(active_prompt)

            with st.chat_message("assistant", avatar=":material/school:"):
                resp = engine.answer_query(
                    active_prompt,
                    model_bundle,
                    anonymized=anonymized,
                    default_profile=default_profile,
                    profiles=allowed_profiles,
                )
                msg_idx = len(st.session_state.messages)
                _render_assistant_response(resp, msg_idx=msg_idx)
            st.session_state.messages.append({"role": "assistant", "response": resp})

with tab_eval:
    st.markdown(
        "**Pipeline:** `FeatureUnion(word 1–2 n-grams + char_wb 3–5 n-grams, sublinear TF)` → `LogisticRegression (C=4.0)` "
        "→ `re / difflib entity extraction` → `Read-only SQLite / ML / Pending Exam Tracker`"
    )
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("5-Fold CV Accuracy", f"{model_bundle['accuracy'] * 100:.1f}%")
    m2.metric("Macro F1", f"{model_bundle['macro_f1'] * 100:.1f}%")
    m3.metric("Training Utterances", f"{len(model_bundle['corpus'])}")
    m4.metric("Intents", f"{len(model_bundle['labels'])}")

    labels = model_bundle["labels"]
    short_labels = [engine.INTENT_LABELS.get(k, k) for k in labels]
    cm = model_bundle["confusion_matrix"]
    cm_rows = [
        {"Actual": short_labels[i], "Predicted": short_labels[j], "Count": int(cm[i][j])}
        for i in range(len(labels))
        for j in range(len(labels))
    ]
    cm_df = pd.DataFrame(cm_rows)
    heatmap = (
        alt.Chart(cm_df, title="5-Fold Stratified Cross-Validation Confusion Matrix")
        .mark_rect()
        .encode(
            x=alt.X("Predicted:N", sort=short_labels, axis=alt.Axis(labelAngle=-35)),
            y=alt.Y("Actual:N", sort=short_labels),
            color=alt.Color("Count:Q", scale=alt.Scale(scheme="greens")),
            tooltip=["Actual", "Predicted", "Count"],
        )
        .properties(height=360)
    )
    text_overlay = heatmap.mark_text(baseline="middle", fontSize=11).encode(
        text="Count:Q",
        color=alt.condition(alt.datum.Count > 5, alt.value("#09090b"), alt.value("#e4e4e7")),
    )
    st.altair_chart(heatmap + text_overlay, width="stretch")

    st.markdown("#### Per-Intent Classification Report")
    rep = model_bundle["report"]
    rep_rows = [
        {
            "Intent": engine.INTENT_LABELS.get(k, k),
            "Precision": round(float(rep[k]["precision"]), 3),
            "Recall": round(float(rep[k]["recall"]), 3),
            "F1-Score": round(float(rep[k]["f1-score"]), 3),
            "Support": int(rep[k]["support"]),
        }
        for k in labels
        if k in rep
    ]
    st.dataframe(pd.DataFrame(rep_rows), hide_index=True, width="stretch")

    with st.expander(f"Misclassified Examples ({len(model_bundle['misclassified'])})", expanded=False):
        if model_bundle["misclassified"]:
            st.dataframe(pd.DataFrame(model_bundle["misclassified"]), hide_index=True, width="stretch")
        else:
            st.success("Zero misclassifications across all 5 cross-validation folds!")

    with st.expander(f"Training Corpus ({len(model_bundle['corpus'])} utterances)", expanded=False):
        corpus_df = pd.DataFrame(
            [{"Utterance": t, "Intent": y} for t, y in model_bundle["corpus"]]
        )
        st.dataframe(corpus_df, hide_index=True, width="stretch")

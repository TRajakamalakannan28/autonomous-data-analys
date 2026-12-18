import streamlit as st
import streamlit.components.v1 as components
import tempfile
import json
from pathlib import Path

from src.data_engine import DataEngine
from src.agent_graph import DataAnalystAgent

st.set_page_config(
    page_title="Autonomous Data Analyst Agent",
    page_icon="📊",
    layout="wide",
)

CHART_PATH = Path("outputs/latest_chart.html")

# --- Session State Setup ---
if "engine" not in st.session_state:
    st.session_state.engine = DataEngine()
if "active_table" not in st.session_state:
    st.session_state.active_table = None
if "profile" not in st.session_state:
    st.session_state.profile = None
if "last_result" not in st.session_state:
    st.session_state.last_result = None

# --- Sidebar: Upload & Privacy Profile ---
with st.sidebar:
    st.title("⚙️ Data & Privacy")
    st.caption("Raw rows stay in DuckDB locally. Only schema metadata is sent to the LLM.")

    uploaded_file = st.file_uploader(
        "Upload CSV, Excel, or Parquet",
        type=["csv", "xlsx", "xls", "parquet"],
    )

    if uploaded_file is not None:
        table_name = Path(uploaded_file.name).stem.replace(" ", "_").lower()
        if st.session_state.active_table != table_name:
            suffix = Path(uploaded_file.name).suffix
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(uploaded_file.getbuffer())
                tmp_path = tmp.name

            with st.spinner("Loading into DuckDB & generating privacy-safe profile..."):
                safe_name = st.session_state.engine.load_file(tmp_path, table_name=table_name)
                st.session_state.active_table = safe_name
                st.session_state.profile = st.session_state.engine.generate_privacy_safe_profile(safe_name)
                st.session_state.last_result = None
                if CHART_PATH.exists():
                    CHART_PATH.unlink()

            st.success(f"Loaded table: `{safe_name}`")

    if st.session_state.profile:
        st.divider()
        st.subheader("🔒 Schema-Only Profile")
        st.metric("Total Rows", st.session_state.profile["total_rows"])
        st.metric("Total Columns", st.session_state.profile["total_columns"])
        with st.expander("View JSON sent to LLM"):
            st.json(st.session_state.profile)

# --- Main Area ---
st.title("📊 Autonomous Data Analyst Agent")
st.markdown("Ask business questions in plain English. The agent writes **read-only SQL**, runs **sandboxed Python**, generates **interactive Plotly charts**, and self-corrects errors.")

if not st.session_state.active_table:
    st.info("👈 Upload a CSV, Excel, or Parquet file from the sidebar to get started.")
    st.stop()

col_main, col_trace = st.columns([1.4, 1.0], gap="large")

with col_main:
    st.subheader("Ask a Business Question")
    user_question = st.text_area(
        "Example: Which region has the highest total sales and how much revenue is lost due to cancellations? Generate a bar chart.",
        height=90,
        label_visibility="collapsed",
        placeholder="Type your business question here...",
    )

    run_btn = st.button("🚀 Run Analysis", type="primary", use_container_width=True)

    if run_btn and user_question.strip():
        if CHART_PATH.exists():
            CHART_PATH.unlink()

        with st.spinner("Agent is planning, querying DuckDB, and analyzing..."):
            try:
                agent = DataAnalystAgent(
                    engine=st.session_state.engine,
                    active_table=st.session_state.active_table,
                    max_turns=6,
                )
                st.session_state.last_result = agent.run(user_question.strip())
            except Exception as e:
                st.error(f"Error running agent: {e}")

    if st.session_state.last_result:
        st.divider()
        st.subheader("📝 Executive Summary")
        st.markdown(st.session_state.last_result["answer"])

        st.caption(
            f"Completed in **{st.session_state.last_result['turns_used']}** turns "
            f"with **{len(st.session_state.last_result['trace'])}** tool calls."
        )

        # Show latest interactive Plotly chart if generated
        if CHART_PATH.exists():
            st.subheader("📈 Generated Visualization")
            html_content = CHART_PATH.read_text(encoding="utf-8")
            components.html(html_content, height=460, scrolling=True)

with col_trace:
    st.subheader("🔍 Agent Reasoning Trace")
    if st.session_state.last_result and st.session_state.last_result["trace"]:
        for i, step in enumerate(st.session_state.last_result["trace"], start=1):
            badge = "✅" if step["status"] == "success" else "❌"
            with st.expander(f"{badge} Step {i} — Turn {step['turn']}: `{step['tool']}`", expanded=(i == 1)):
                st.markdown("**Input:**")
                if step["tool"] == "run_sql_query":
                    st.code(step["input"].get("query", ""), language="sql")
                else:
                    st.code(step["input"].get("code", ""), language="python")

                st.markdown("**Output:**")
                st.json(step["output"])
    else:
        st.caption("Run an analysis to inspect the live SQL queries, Python code, and tool outputs here.")

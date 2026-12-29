import html
import os
import sys
import uuid

import streamlit as st

# Let `streamlit run app/ui.py` import project modules from the repository root.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.graph import build_copilot_graph
from agent.observability import trace_workflow
from app.config import settings
from tools.servicenow_client import resolve_incident, update_incident_work_notes


st.set_page_config(
    page_title="Incident Intelligence | ServiceNow Copilot",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .stApp { background: #f4f7fb; color: #162238; }
      .block-container { max-width: 1500px; padding-top: 1.7rem; padding-bottom: 3rem; }
      [data-testid="stSidebar"] { background: #101c31; border-right: 1px solid #21324d; }
      [data-testid="stSidebar"] h1, [data-testid="stSidebar"] h2,
      [data-testid="stSidebar"] h3, [data-testid="stSidebar"] p,
      [data-testid="stSidebar"] label { color: #edf3fc; }
      [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p { color: #aab8cc; }
      [data-testid="stMetric"] { background: #ffffff; border: 1px solid #e1e8f0;
        padding: 16px 18px; border-radius: 14px; box-shadow: 0 3px 12px rgba(23,43,77,.04); }
      [data-testid="stMetricLabel"] { color: #66758b; }
      [data-testid="stMetricValue"] { color: #17263c; }
      .stButton > button { border-radius: 10px; font-weight: 650; min-height: 2.8rem; }
      .stTabs [data-baseweb="tab-list"] { gap: 8px; background: #e9eef5; padding: 6px; border-radius: 12px; }
      .stTabs [data-baseweb="tab"] { border-radius: 9px; padding: 8px 16px; }
      .hero { display:flex; align-items:center; justify-content:space-between; gap:24px;
        padding: 26px 30px; border-radius: 18px; color:#f7faff; margin-bottom:20px;
        background:linear-gradient(115deg,#12233d 0%,#1c3d60 62%,#116c78 100%);
        box-shadow:0 12px 28px rgba(18,35,61,.16); }
      .hero h1 { color:#fff; font-size:2rem; margin:.28rem 0 .35rem; letter-spacing:-.03em; }
      .hero p { color:#c2d2e5; margin:0; font-size:.96rem; }
      .eyebrow { color:#80ded0; font-size:.72rem; font-weight:750; letter-spacing:.13em; }
      .hero-pill { border:1px solid rgba(255,255,255,.23); background:rgba(255,255,255,.09);
        border-radius:999px; padding:9px 13px; color:#edf8ff; font-size:.78rem; font-weight:700; white-space:nowrap; }
      .incident-strip { display:flex; align-items:center; justify-content:space-between; gap:16px;
        background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:16px 20px;
        margin:0 0 18px; box-shadow:0 3px 12px rgba(23,43,77,.035); }
      .incident-id { color:#166b78; font-weight:800; font-size:.83rem; letter-spacing:.06em; }
      .incident-title { color:#1b2a41; font-size:1.07rem; font-weight:700; margin-top:4px; }
      .incident-meta { color:#77859a; font-size:.82rem; margin-top:5px; }
      .status-pill { display:inline-block; border-radius:999px; padding:7px 12px; font-size:.76rem;
        font-weight:750; background:#e6f5f2; color:#14685f; white-space:nowrap; }
      .section-kicker { font-size:.73rem; letter-spacing:.1em; color:#74839a; font-weight:800; text-transform:uppercase; margin-bottom:5px; }
      .card { background:#fff; border:1px solid #e1e8f0; border-radius:14px; padding:18px 20px;
        box-shadow:0 3px 12px rgba(23,43,77,.035); margin-bottom:12px; }
      .card-title { color:#25364e; font-size:1rem; font-weight:750; margin-bottom:8px; }
      .card-copy { color:#5d6e84; font-size:.9rem; line-height:1.55; }
      .empty-state { background:#fff; border:1px dashed #c8d4e2; border-radius:16px; padding:30px; color:#66758b; }
      div[data-testid="stExpander"] { background:#fff; border:1px solid #e1e8f0; border-radius:12px; }
    </style>
    """,
    unsafe_allow_html=True,
)


if "graph" not in st.session_state:
    st.session_state.graph = build_copilot_graph()
if "thread_id" not in st.session_state:
    st.session_state.thread_id = None
if "current_state" not in st.session_state:
    st.session_state.current_state = None
if "awaiting_approval" not in st.session_state:
    st.session_state.awaiting_approval = False


with st.sidebar:
    st.markdown("### ◈ Incident Intelligence")
    st.markdown("Operations workspace · AI-assisted triage")
    st.divider()
    st.markdown("#### New incident")
    ticket_num = st.text_input("Incident number", value="INC0099101")
    service_name = st.text_input("Service / configuration item", value="checkout-api")
    short_desc = st.text_input(
        "Summary", value="Checkout API returning HTTP 502 Bad Gateway errors"
    )
    desc = st.text_area(
        "Incident details",
        value="Multiple customers report payment failures on /api/v1/checkout/confirm. High latency and 502 errors observed.",
        height=130,
    )
    run_triage = st.button("Run incident triage", type="primary", use_container_width=True)
    st.divider()
    st.caption(f"MODEL  ·  {settings.LLM_PROVIDER.upper()}")
    st.caption("RETRIEVAL  ·  Chroma + BM25 + reranker")
    st.caption("EXECUTION  ·  Read-only dry run")


st.markdown(
    '<div class="hero"><div><div class="eyebrow">INCIDENT RESPONSE WORKSPACE</div>'
    '<h1>Incident intelligence</h1>'
    '<p>Correlate service signals with verified incident history, then choose the next step.</p>'
    '</div><div class="hero-pill">● &nbsp; TRIAGE CONTROL ROOM</div></div>',
    unsafe_allow_html=True,
)


if run_triage:
    st.session_state.thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": st.session_state.thread_id}}
    initial_input = {
        "ticket_number": ticket_num,
        "service_name": service_name,
        "short_description": short_desc,
        "description": desc,
        "incident_time": "",
    }
    with st.spinner("Correlating logs and searching resolved incidents…"):
        with trace_workflow(st.session_state.thread_id):
            for _ in st.session_state.graph.stream(initial_input, config, stream_mode="values"):
                pass
        snapshot = st.session_state.graph.get_state(config)
        st.session_state.current_state = snapshot.values
        st.session_state.awaiting_approval = "execute_remediation" in snapshot.next


state = st.session_state.current_state
if not state:
    st.markdown(
        '<div class="empty-state"><div class="section-kicker">Ready for investigation</div>'
        '<div class="card-title">Start with an incident from the left panel</div>'
        '<div class="card-copy">The copilot will gather matching service logs, retrieve related resolved tickets and runbooks, and prepare an evidence-backed recommendation.</div></div>',
        unsafe_allow_html=True,
    )
else:
    ticket = html.escape(str(state.get("ticket_number", "Incident")))
    service = html.escape(str(state.get("service_name", "Unknown service")))
    summary = html.escape(str(state.get("short_description", "Incident triage")))
    status = "Awaiting approval" if st.session_state.awaiting_approval else state.get("final_status", "Triage complete")
    status = html.escape(str(status))
    st.markdown(
        f'<div class="incident-strip"><div><div class="incident-id">{ticket}</div>'
        f'<div class="incident-title">{summary}</div><div class="incident-meta">Service / CI: {service}</div></div>'
        f'<div class="status-pill">{status}</div></div>',
        unsafe_allow_html=True,
    )

    evidence_tab, diagnosis_tab, decision_tab = st.tabs(
        ["◉  Evidence", "⌁  Diagnosis", "✓  Decision & handoff"]
    )

    with evidence_tab:
        log_col, rag_col = st.columns([1.05, 1], gap="large")
        with log_col:
            st.markdown('<div class="section-kicker">Live signal</div>', unsafe_allow_html=True)
            st.subheader("Service logs")
            st.caption("OpenSearch query or local sample fallback · recent WARN / ERROR events")
            st.code(state.get("opensearch_logs", "No service logs returned."), language="log")
        with rag_col:
            st.markdown('<div class="section-kicker">Historical evidence</div>', unsafe_allow_html=True)
            st.subheader("Related incidents & runbooks")
            st.caption("Dense retrieval + BM25 fusion + cross-encoder reranking")
            st.text_area(
                "Retrieved evidence",
                value=state.get("rag_context", "No related evidence returned."),
                height=330,
                disabled=True,
                label_visibility="collapsed",
            )

    with diagnosis_tab:
        score = max(0, min(100, int(state.get("confidence_score", 0))))
        metric_cols = st.columns([1, 1, 1.35], gap="medium")
        metric_cols[0].metric("Evidence confidence", f"{score}%", help="Model-estimated confidence based on logs and retrieved evidence.")
        metric_cols[1].metric("Safety gate", "Passed" if state.get("is_safe_command") else "Review")
        metric_cols[2].metric("Suggested assignment", state.get("target_team", "L2 Support"))
        st.progress(score / 100, text="Confidence threshold for human approval: 75%")

        root_col, action_col = st.columns([1, 1], gap="large")
        with root_col:
            st.markdown('<div class="card"><div class="section-kicker">Probable cause</div><div class="card-copy">' + html.escape(str(state.get("root_cause", "Not available"))).replace("\n", "<br>") + "</div></div>", unsafe_allow_html=True)
        with action_col:
            st.markdown('<div class="card"><div class="section-kicker">Suggested next action</div><div class="card-copy">' + html.escape(str(state.get("proposed_fix", "Manual investigation required."))).replace("\n", "<br>") + "</div></div>", unsafe_allow_html=True)
        st.info("Recommendations are for human review. The approved action in this POC is read-only and does not execute a production fix.")

        if state.get("stage_metrics") or state.get("token_usage"):
            with st.expander("Pipeline performance"):
                stage_metrics = state.get("stage_metrics", {})
                st.metric("Total node time", f"{sum(stage_metrics.values()):.0f} ms")
                perf_col, token_col = st.columns(2)
                with perf_col:
                    st.caption("Node latency · milliseconds")
                    st.json(stage_metrics)
                with token_col:
                    st.caption("Model token usage")
                    st.json(state.get("token_usage", {}))

    with decision_tab:
        if st.session_state.awaiting_approval:
            st.markdown('<div class="section-kicker">Human approval required</div>', unsafe_allow_html=True)
            st.subheader("Review the recommendation before continuing")
            st.warning("Approval runs a read-only dry run only. It will not change the production service.")
            approve_col, escalate_col = st.columns(2, gap="large")
            config = {"configurable": {"thread_id": st.session_state.thread_id}}
            if approve_col.button("Approve read-only dry run", type="primary", use_container_width=True):
                st.session_state.graph.update_state(config, {"human_approved": True})
                with trace_workflow(st.session_state.thread_id):
                    for _ in st.session_state.graph.stream(None, config, stream_mode="values"):
                        pass
                st.session_state.current_state = st.session_state.graph.get_state(config).values
                st.session_state.awaiting_approval = False
                st.rerun()
            if escalate_col.button("Reject dry run · prepare L2 handoff", use_container_width=True):
                st.session_state.graph.update_state(config, {"human_approved": False})
                with trace_workflow(st.session_state.thread_id):
                    for _ in st.session_state.graph.stream(None, config, stream_mode="values"):
                        pass
                st.session_state.current_state = st.session_state.graph.get_state(config).values
                st.session_state.awaiting_approval = False
                st.rerun()
        else:
            st.markdown('<div class="section-kicker">Outcome & handoff</div>', unsafe_allow_html=True)
            st.subheader("Choose what happens to this incident")
            st.success(state.get("final_status", "Triage complete"))
            if state.get("work_notes"):
                with st.expander("Preview ServiceNow work notes"):
                    st.code(state.get("work_notes", ""), language="text")

            if not state.get("outcome_action"):
                resolve_col, handoff_col = st.columns(2, gap="large")
                with resolve_col:
                    st.markdown('<div class="card"><div class="section-kicker">Resolve</div><div class="card-copy">Close the incident after the service owner confirms recovery.</div></div>', unsafe_allow_html=True)
                    verified = st.checkbox("I verified the issue is fixed and the service is healthy", key=f"verified-{state['ticket_number']}")
                    if st.button("Resolve incident", type="primary", disabled=not verified, use_container_width=True):
                        resolution = f"Operator confirmed service recovery.\n\nAI triage summary: {state.get('root_cause', '')}\nVerification: operator attested service is healthy."
                        try:
                            if settings.SERVICENOW_INSTANCE_URL:
                                resolve_incident(state["ticket_number"], resolution)
                            state["outcome_action"] = "resolved"
                            state["final_status"] = "Resolved after operator verification" if settings.SERVICENOW_INSTANCE_URL else "Resolution recorded locally; ServiceNow is not configured"
                            state["work_notes"] = resolution
                            st.session_state.current_state = state
                            st.rerun()
                        except Exception as exc:
                            st.error(f"ServiceNow resolve failed ({type(exc).__name__}). Check resolved-state configuration and API permissions.")
                with handoff_col:
                    team = state.get("target_team", "L2 Support")
                    st.markdown('<div class="card"><div class="section-kicker">Escalate</div><div class="card-copy">Send the evidence and recommendation to the suggested resolver group.</div></div>', unsafe_allow_html=True)
                    if st.button(f"Escalate to {team}", use_container_width=True):
                        notes = state.get("work_notes", "") or f"[AI Copilot] Escalation requested to {team}.\nProbable cause: {state.get('root_cause', '')}\nSuggested investigation: {state.get('proposed_fix', '')}"
                        group_id = settings.SERVICENOW_GROUP_SYS_IDS.get(team)
                        try:
                            if settings.SERVICENOW_INSTANCE_URL:
                                update_incident_work_notes(state["ticket_number"], notes, assignment_group=group_id)
                            state["outcome_action"] = "escalated"
                            if settings.SERVICENOW_INSTANCE_URL and group_id:
                                state["final_status"] = f"Escalated to {team} in ServiceNow"
                            elif settings.SERVICENOW_INSTANCE_URL:
                                state["final_status"] = f"Escalation noted for {team}; configure its group sys_id to reassign in ServiceNow"
                            else:
                                state["final_status"] = f"Escalation recorded locally for {team}; ServiceNow is not configured"
                            state["work_notes"] = notes
                            st.session_state.current_state = state
                            st.rerun()
                        except Exception as exc:
                            st.error(f"ServiceNow escalation update failed ({type(exc).__name__}). Check credentials and group mapping.")
            elif state.get("outcome_action") == "escalated" and settings.SERVICENOW_INSTANCE_URL and not settings.SERVICENOW_GROUP_SYS_IDS.get(state.get("target_team", "")):
                st.info("Work notes were sent, but assignment was not changed. Add the team-to-sys_id mapping to SERVICENOW_GROUP_SYS_IDS.")

import json
import re

from pydantic import BaseModel, Field
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from agent.prompts import DIAGNOSIS_SYSTEM_PROMPT, DIAGNOSIS_USER_TEMPLATE
from agent.observability import TokenUsageCallback, init_observability, trace_node
from agent.state import IncidentState
from app.config import get_llm
from rag.retriever import search_knowledge_base
from tools.opensearch_client import fetch_service_logs
from tools.remediation_runner import run_approved_action


class DiagnosisOutput(BaseModel):
    root_cause: str = Field(description="Evidence-based probable cause")
    proposed_fix: str = Field(description="Human-review recommendation; never claim it ran")
    confidence_score: int = Field(ge=0, le=100)
    target_team: str


@trace_node("gather_logs")
def gather_logs_node(state: IncidentState) -> dict:
    return {"opensearch_logs": fetch_service_logs(state["service_name"], incident_time=state.get("incident_time"))}


@trace_node("retrieve_knowledge")
def retrieve_knowledge_node(state: IncidentState) -> dict:
    query = f"Service: {state['service_name']} Issue: {state['short_description']} Details: {state['description']} Logs: {state['opensearch_logs'][:500]}"
    return {"rag_context": search_knowledge_base(query, k=4)}


@trace_node("diagnose_incident")
def diagnose_incident_node(state: IncidentState) -> dict:
    llm = get_llm(temperature=0.0)
    usage = TokenUsageCallback()
    call_config = {"callbacks": [usage]}
    prompt = DIAGNOSIS_SYSTEM_PROMPT + "\n\n" + DIAGNOSIS_USER_TEMPLATE.format(
        ticket_number=state["ticket_number"], service_name=state["service_name"],
        short_description=state["short_description"], description=state["description"],
        opensearch_logs=state["opensearch_logs"], rag_context=state["rag_context"])
    try:
        result: DiagnosisOutput = llm.with_structured_output(DiagnosisOutput).invoke(prompt, config=call_config)
        values = result.model_dump()
    except Exception:
        try:
            raw = llm.invoke(prompt + "\nReturn JSON keys root_cause, proposed_fix, confidence_score, target_team.", config=call_config).content
            match = re.search(r"\{.*\}", str(raw), re.DOTALL)
            data = json.loads(match.group(0)) if match else {}
            values = DiagnosisOutput(
                root_cause=str(data.get("root_cause", "Diagnosis could not be validated.")),
                proposed_fix=str(data.get("proposed_fix", "Manual investigation required.")),
                confidence_score=max(0, min(100, int(data.get("confidence_score", 0)))),
                target_team=str(data.get("target_team", "L2-App-Support")),
            ).model_dump()
        except Exception:
            values = DiagnosisOutput(root_cause="Diagnosis could not be validated.", proposed_fix="Manual investigation required.", confidence_score=0, target_team="L2-App-Support").model_dump()
    # Recommendations are never passed to a shell. This extra scan routes obviously risky text to L2.
    risky = re.compile(r"\b(rm\s+-rf|drop\s+(table|database)|truncate\s+table|delete\s+from|mkfs|shutdown|reboot)\b", re.I)
    return {**values, "is_safe_command": not bool(risky.search(values["proposed_fix"])), "token_usage": {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens, "total_tokens": usage.total_tokens}}


def route_after_diagnosis(state: IncidentState) -> str:
    return "human_approval" if state["is_safe_command"] and state["confidence_score"] >= 75 else "escalate_l2"


@trace_node("escalate_l2")
def escalate_l2_node(state: IncidentState) -> dict:
    reason = "Recommendation flagged for risk review" if not state["is_safe_command"] else f"Evidence confidence ({state['confidence_score']}%) is below the review threshold"
    notes = f"[AI Copilot Triage Note - Routed to {state['target_team']}]\nReason: {reason}\nProbable cause: {state['root_cause']}\nSuggested investigation: {state['proposed_fix']}"
    return {"route_decision": "escalate_l2", "final_status": f"Escalated to {state['target_team']}", "work_notes": notes}


@trace_node("execute_remediation_dry_run")
def execute_remediation_node(state: IncidentState) -> dict:
    if not state.get("human_approved", False):
        return {"route_decision": "escalate_l2", "final_status": f"Rejected by operator; escalated to {state['target_team']}", "work_notes": f"[AI Copilot] Operator rejected dry-run action. Routed to {state['target_team']}."}
    result = run_approved_action("collect_diagnostics", state["service_name"], approved=True)
    notes = f"[AI Copilot Dry-Run Result]\nProbable cause: {state['root_cause']}\nAction: {result.action_id}\nResult: {result.detail}\nNo remediation was executed; ticket remains open for operator verification."
    return {"route_decision": "dry_run", "final_status": "Approved dry run completed; no remediation executed", "work_notes": notes}


def build_copilot_graph():
    init_observability()
    workflow = StateGraph(IncidentState)
    workflow.add_node("gather_logs", gather_logs_node)
    workflow.add_node("retrieve_knowledge", retrieve_knowledge_node)
    workflow.add_node("diagnose_incident", diagnose_incident_node)
    workflow.add_node("escalate_l2", escalate_l2_node)
    workflow.add_node("execute_remediation", execute_remediation_node)
    workflow.set_entry_point("gather_logs")
    workflow.add_edge("gather_logs", "retrieve_knowledge")
    workflow.add_edge("retrieve_knowledge", "diagnose_incident")
    workflow.add_conditional_edges("diagnose_incident", route_after_diagnosis, {"human_approval": "execute_remediation", "escalate_l2": "escalate_l2"})
    workflow.add_edge("escalate_l2", END)
    workflow.add_edge("execute_remediation", END)
    return workflow.compile(checkpointer=MemorySaver(), interrupt_before=["execute_remediation"])

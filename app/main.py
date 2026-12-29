"""Authenticated ServiceNow webhook receiver for the incident triage POC."""
import hmac
import uuid
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from langchain_core.runnables import RunnableConfig

from agent.graph import build_copilot_graph
from agent.observability import trace_workflow
from app.config import settings
from tools.servicenow_client import normalize_webhook_incident, update_incident_work_notes

app = FastAPI(title="ServiceNow AI Incident Copilot", version="0.2.0")
graph = build_copilot_graph()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "remediation_mode": settings.REMEDIATION_MODE}


@app.post("/webhooks/servicenow")
def service_now_webhook(payload: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
    expected = settings.SERVICENOW_WEBHOOK_TOKEN
    if not expected:
        raise HTTPException(503, "Webhook authentication is not configured")
    supplied = (authorization or "").removeprefix("Bearer ")
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Invalid webhook credential")
    incident = normalize_webhook_incident(payload)
    missing = [key for key in ("ticket_number", "service_name", "short_description") if not incident[key]]
    if missing:
        raise HTTPException(422, f"Missing required incident fields: {', '.join(missing)}")
    config: RunnableConfig = {"configurable": {"thread_id": str(uuid.uuid4())}}
    try:
        with trace_workflow(config["configurable"]["thread_id"]):
            for _ in graph.stream(incident, config, stream_mode="values"):
                pass
        state = graph.get_state(config).values
        pending = "execute_remediation" in graph.get_state(config).next
        if not pending and settings.SERVICENOW_INSTANCE_URL and state.get("work_notes"):
            update_incident_work_notes(incident["ticket_number"], state["work_notes"])
        return {"ticket_number": incident["ticket_number"], "thread_id": config["configurable"]["thread_id"], "approval_required": pending, "status": state.get("final_status", "awaiting human review"), "confidence_score": state.get("confidence_score", 0), "work_notes_written": bool(settings.SERVICENOW_INSTANCE_URL and not pending)}
    except Exception as exc:
        raise HTTPException(502, f"Incident triage failed ({type(exc).__name__}); investigate application logs") from exc


@app.post("/incidents/{thread_id}/decision")
def human_decision(thread_id: str, approved: bool, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    expected = settings.SERVICENOW_WEBHOOK_TOKEN
    supplied = (authorization or "").removeprefix("Bearer ")
    if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Invalid webhook credential")
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    snapshot = graph.get_state(config)
    if "execute_remediation" not in snapshot.next:
        raise HTTPException(409, "Incident is not waiting for an approval decision")
    graph.update_state(config, {"human_approved": approved})
    with trace_workflow(thread_id):
        for _ in graph.stream(None, config, stream_mode="values"):
            pass
    state = graph.get_state(config).values
    if settings.SERVICENOW_INSTANCE_URL and state.get("ticket_number") and state.get("work_notes"):
        update_incident_work_notes(state["ticket_number"], state["work_notes"])
    return {"status": state.get("final_status", "decision recorded"), "work_notes_written": bool(settings.SERVICENOW_INSTANCE_URL)}

from typing import Annotated, TypedDict, Optional
from agent.observability import merge_metrics


class IncidentState(TypedDict):
    stage_metrics: Annotated[dict[str, float], merge_metrics]
    token_usage: Annotated[dict[str, int], merge_metrics]
    # Incoming ServiceNow Ticket Details
    ticket_number: str
    service_name: str
    short_description: str
    description: str
    incident_time: str

    # Gathered Context
    opensearch_logs: str
    rag_context: str

    # AI Diagnosis & Remediation Plan
    root_cause: str
    proposed_fix: str
    confidence_score: int
    target_team: str
    is_safe_command: bool

    # Routing & Human-in-the-Loop Execution
    route_decision: str          # "human_approval" or "escalate_l2"
    human_approved: Optional[bool]
    final_status: str
    work_notes: str

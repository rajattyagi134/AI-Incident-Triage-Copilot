from typing import Any
from urllib.parse import quote

import httpx

from app.config import settings
from rag.scrub_pii import mask_text


def _base_url() -> str:
    url = settings.SERVICENOW_INSTANCE_URL.rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("SERVICENOW_INSTANCE_URL must use HTTPS")
    if not settings.SERVICENOW_USERNAME or not settings.SERVICENOW_PASSWORD:
        raise ValueError("ServiceNow credentials are not configured")
    return url


def get_incident(number: str) -> dict[str, Any]:
    url = f"{_base_url()}/api/now/table/{quote(settings.SERVICENOW_TABLE, safe='')}"
    response = httpx.get(url, params={"sysparm_query": f"number={number}", "sysparm_limit": 1}, auth=(settings.SERVICENOW_USERNAME, settings.SERVICENOW_PASSWORD), timeout=15)
    response.raise_for_status()
    rows = response.json().get("result", [])
    if not rows:
        raise LookupError(f"Incident {number} not found")
    return rows[0]


def update_incident_work_notes(number: str, notes: str, assignment_group: str | None = None) -> dict[str, Any]:
    """Append scrubbed internal notes. Assignment is only changed when an explicit sys_id is supplied."""
    incident = get_incident(number)
    sys_id = incident.get("sys_id")
    if not sys_id:
        raise ValueError("ServiceNow response did not include sys_id")
    payload: dict[str, str] = {"work_notes": mask_text(notes)}
    if assignment_group:
        payload["assignment_group"] = assignment_group
    url = f"{_base_url()}/api/now/table/{quote(settings.SERVICENOW_TABLE, safe='')}/{quote(str(sys_id), safe='')}"
    response = httpx.patch(url, json=payload, auth=(settings.SERVICENOW_USERNAME, settings.SERVICENOW_PASSWORD), timeout=15)
    response.raise_for_status()
    return response.json().get("result", {})


def resolve_incident(number: str, resolution_notes: str) -> dict[str, Any]:
    """Mark an incident resolved only after an operator explicitly confirms verification."""
    incident = get_incident(number)
    sys_id = incident.get("sys_id")
    if not sys_id:
        raise ValueError("ServiceNow response did not include sys_id")
    url = f"{_base_url()}/api/now/table/{quote(settings.SERVICENOW_TABLE, safe='')}/{quote(str(sys_id), safe='')}"
    payload = {"state": settings.SERVICENOW_RESOLVED_STATE, "close_notes": mask_text(resolution_notes)}
    response = httpx.patch(url, json=payload, auth=(settings.SERVICENOW_USERNAME, settings.SERVICENOW_PASSWORD), timeout=15)
    response.raise_for_status()
    return response.json().get("result", {})


def normalize_webhook_incident(payload: dict[str, Any]) -> dict[str, str]:
    """Map common ServiceNow webhook field names to the copilot's minimal incident schema."""
    record = payload.get("record", payload)
    def value(*keys: str, default: str = "") -> str:
        for key in keys:
            v = record.get(key)
            if isinstance(v, dict):
                v = v.get("display_value") or v.get("value")
            if v is not None and str(v).strip():
                return str(v).strip()
        return default
    return {
        "ticket_number": value("number", "ticket_number"),
        "service_name": value("cmdb_ci", "service", "service_name", "business_service"),
        "short_description": mask_text(value("short_description", "shortDescription")),
        "description": mask_text(value("description", "details")),
        "incident_time": value("opened_at", "sys_created_on", "timestamp"),
    }

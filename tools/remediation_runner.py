"""Safe action registry. This POC intentionally has no shell or remote execution path."""
from dataclasses import dataclass

from app.config import settings


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    status: str
    detail: str


# Registry entries are typed operations, not model-generated command strings.
ALLOWED_ACTIONS = {
    "collect_diagnostics": "Collect read-only diagnostics for the named service.",
}


def run_approved_action(action_id: str, service_name: str, approved: bool) -> ActionResult:
    if action_id not in ALLOWED_ACTIONS:
        raise ValueError("Action is not present in the approved action registry")
    if not approved:
        return ActionResult(action_id, "rejected", "Operator rejected the proposed action.")
    if not service_name.strip():
        raise ValueError("A service name is required")
    if settings.REMEDIATION_MODE != "dry_run":
        raise RuntimeError("Only dry_run mode is supported by this project")
    return ActionResult(action_id, "dry_run", f"Would collect read-only diagnostics for {service_name}; no command was executed.")

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from opensearchpy import OpenSearch

from app.config import settings
from rag.scrub_pii import mask_text


def _client() -> OpenSearch:
    if not settings.OPENSEARCH_PASSWORD:
        raise ValueError("OPENSEARCH_PASSWORD must be configured when OpenSearch is enabled")
    kwargs: dict[str, Any] = {
        "hosts": [settings.OPENSEARCH_HOST],
        "http_auth": (settings.OPENSEARCH_USER, settings.OPENSEARCH_PASSWORD),
        "use_ssl": settings.OPENSEARCH_HOST.lower().startswith("https://"),
        "verify_certs": True,
    }
    if settings.OPENSEARCH_CA_CERTS:
        kwargs["ca_certs"] = settings.OPENSEARCH_CA_CERTS
    return OpenSearch(**kwargs)


def _load_sample_logs() -> list[dict[str, Any]]:
    path = Path(__file__).resolve().parents[1] / "data" / "sample_logs.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def fetch_service_logs(service_name: str, minutes: int | None = None, incident_time: str | None = None) -> str:
    """Fetch recent service logs. Every returned free-text field is scrubbed before use by an LLM."""
    service = service_name.strip()
    if not service:
        return "No service name supplied; log lookup skipped."
    minutes = minutes or settings.OPENSEARCH_WINDOW_MINUTES
    logs: list[dict[str, Any]]
    if settings.OPENSEARCH_ENABLED:
        try:
            time_filter: dict[str, str] = {"gte": f"now-{minutes}m"}
            if incident_time:
                try:
                    stamp = datetime.fromisoformat(incident_time.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    time_filter = {
                        "gte": datetime.fromtimestamp(stamp.timestamp() - minutes * 60, timezone.utc).isoformat(),
                        "lte": datetime.fromtimestamp(stamp.timestamp() + minutes * 60, timezone.utc).isoformat(),
                    }
                except ValueError:
                    pass
            query = {
                "size": 100,
                "sort": [{"@timestamp": {"order": "desc"}}],
                "query": {"bool": {"filter": [
                    {"term": {"service.keyword": service}},
                    {"terms": {"level.keyword": ["ERROR", "WARN", "FATAL"]}},
                    {"range": {"@timestamp": time_filter}},
                ]}},
            }
            response = _client().search(index=settings.OPENSEARCH_INDEX, body=query)
            logs = [hit.get("_source", {}) for hit in response.get("hits", {}).get("hits", [])]
        except Exception as exc:
            return f"[OpenSearch lookup failed: {type(exc).__name__}; use manual investigation.]"
    else:
        logs = [r for r in _load_sample_logs() if service.lower() == str(r.get("service", "")).lower() and str(r.get("level", "")).upper() in {"ERROR", "WARN", "FATAL"}]

    if not logs:
        return f"No ERROR/WARN logs found for service '{mask_text(service)}'."
    rows = []
    for row in logs[:100]:
        message = mask_text(str(row.get("message", "")))
        host = mask_text(str(row.get("host", "unknown")))
        trace = mask_text(str(row.get("trace_id", "N/A")))
        rows.append(f"[{row.get('@timestamp', 'N/A')}] [{row.get('level', 'LOG')}] (Host: {host} | Trace: {trace}) {message}")
    return "\n".join(rows)[:settings.LOGS_MAX_CHARS]

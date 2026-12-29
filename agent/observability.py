"""Optional LangSmith/Phoenix tracing plus lightweight per-node latency and token metrics."""
import os
import time
from contextlib import nullcontext
from contextlib import contextmanager
from functools import wraps
from threading import Lock
from typing import Any, Callable

from app.config import settings
from langchain_core.callbacks import BaseCallbackHandler

_init_lock = Lock()
_initialized = False


def init_observability() -> None:
    global _initialized
    if _initialized or settings.OBSERVABILITY_PROVIDER == "none":
        return
    with _init_lock:
        if _initialized:
            return
        if settings.OBSERVABILITY_PROVIDER == "langsmith":
            if not settings.LANGSMITH_API_KEY:
                raise ValueError("LANGSMITH_API_KEY required when OBSERVABILITY_PROVIDER=langsmith")
            os.environ["LANGSMITH_TRACING"] = "true"
            os.environ["LANGSMITH_API_KEY"] = settings.LANGSMITH_API_KEY
            os.environ["LANGSMITH_PROJECT"] = settings.LANGSMITH_PROJECT
            os.environ["LANGSMITH_HIDE_INPUTS"] = "true"
            os.environ["LANGSMITH_HIDE_OUTPUTS"] = "true"
        elif settings.OBSERVABILITY_PROVIDER == "phoenix":
            if settings.PHOENIX_API_KEY:
                os.environ["PHOENIX_API_KEY"] = settings.PHOENIX_API_KEY
            os.environ["PHOENIX_COLLECTOR_ENDPOINT"] = settings.PHOENIX_COLLECTOR_ENDPOINT
            os.environ["PHOENIX_PROJECT_NAME"] = settings.PHOENIX_PROJECT_NAME
            os.environ["OPENINFERENCE_HIDE_INPUTS"] = "true"
            os.environ["OPENINFERENCE_HIDE_OUTPUTS"] = "true"
            from phoenix.otel import register
            from openinference.instrumentation import TraceConfig
            from openinference.instrumentation.langchain import LangChainInstrumentor
            provider = register(project_name=settings.PHOENIX_PROJECT_NAME, auto_instrument=False)
            privacy_config = TraceConfig(hide_inputs=True, hide_outputs=True, hide_input_messages=True, hide_output_messages=True)
            LangChainInstrumentor().instrument(tracer_provider=provider, config=privacy_config)
        _initialized = True


def trace_node(name: str):
    """Add node duration to graph state and an OpenTelemetry span when installed."""
    def decorate(fn: Callable[..., dict[str, Any]]):
        @wraps(fn)
        def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
            started = time.perf_counter()
            context = nullcontext(None)
            try:
                from opentelemetry import trace
                context = trace.get_tracer("servicenow-ai-copilot").start_as_current_span(name)
            except ImportError:
                pass
            with context as span:
                try:
                    result = fn(*args, **kwargs)
                    duration_ms = round((time.perf_counter() - started) * 1000, 2)
                    if span:
                        span.set_attribute("workflow.node", name)
                        span.set_attribute("workflow.status", "ok")
                        span.set_attribute("workflow.duration_ms", duration_ms)
                        for key, value in (result.get("token_usage", {}) or {}).items():
                            if isinstance(value, (int, float)):
                                span.set_attribute(f"llm.{key}", value)
                    metrics = dict(result.get("stage_metrics", {}))
                    metrics[name] = duration_ms
                    return {**result, "stage_metrics": metrics}
                except Exception as exc:
                    if span:
                        span.set_attribute("workflow.node", name)
                        span.set_attribute("workflow.status", "error")
                        span.record_exception(exc)
                    raise
        return wrapped
    return decorate


@contextmanager
def trace_workflow(thread_id: str):
    """Create a parent span so Phoenix shows one trace for a complete graph pass."""
    context = nullcontext(None)
    try:
        from opentelemetry import trace
        context = trace.get_tracer("servicenow-ai-copilot").start_as_current_span("incident_triage")
    except ImportError:
        pass
    with context as span:
        if span:
            span.set_attribute("workflow.thread_id", thread_id)
        yield span


class TokenUsageCallback(BaseCallbackHandler):
    """LangChain callback collecting usage_metadata when providers expose it."""
    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        try:
            result = response.generations[0][0].message
            usage = getattr(result, "usage_metadata", None) or {}
            if usage:
                prompt_tokens = int(usage.get("input_tokens", 0))
                completion_tokens = int(usage.get("output_tokens", 0))
                self.prompt_tokens += prompt_tokens
                self.completion_tokens += completion_tokens
                self.total_tokens += int(usage.get("total_tokens", prompt_tokens + completion_tokens))
                return
            metadata = getattr(result, "response_metadata", {}) or {}
            usage = metadata.get("token_usage", {}) or metadata.get("usage", {}) or {}
            self.prompt_tokens += int(usage.get("prompt_tokens", usage.get("input_tokens", 0)))
            self.completion_tokens += int(usage.get("completion_tokens", usage.get("output_tokens", 0)))
            self.total_tokens += int(usage.get("total_tokens", self.prompt_tokens + self.completion_tokens))
        except (AttributeError, IndexError, TypeError, ValueError):
            return


def merge_metrics(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    return {**(left or {}), **(right or {})}

"""Run RAGAS grounding/relevance metrics and write the measured scores to README.md."""
import json
import asyncio
from pathlib import Path
from statistics import mean

from agent.observability import init_observability
from app.config import get_llm, get_embeddings
from app.config import settings
from rag.retriever import hybrid_search
from rag.scrub_pii import mask_text

CASES = [
    {
        "query": "What resolved the incident where the Oracle listener process was not running?",
        "relevant_ticket": "INC0703386",
        "reference": "The database server was down. The database team restarted it, after which the application became available.",
    },
    {
        "query": "What fixed the portal connection failures caused by a full disk?",
        "relevant_ticket": "INC0830826",
        "reference": "Disk space was full. The team cleared service provider log files and restarted the portal application.",
    },
]
README = Path(__file__).resolve().parents[1] / "README.md"
REPORT = Path(__file__).resolve().parent / "latest_report.json"
START = "<!-- RAGAS_RESULTS_START -->"
END = "<!-- RAGAS_RESULTS_END -->"


def main() -> None:
    try:
        from openai import OpenAI
        from ragas.embeddings import BaseRagasEmbedding
        from ragas.llms import llm_factory
        from ragas.metrics.collections import AnswerRelevancy, ContextPrecision, Faithfulness
    except ImportError as exc:
        raise SystemExit("RAGAS >=0.4 is required; install requirements.txt and retry.") from exc

    init_observability()
    llm = get_llm(temperature=0.0)
    if settings.LLM_PROVIDER == "ollama":
        client = OpenAI(api_key="ollama", base_url=f"{settings.OLLAMA_BASE_URL.rstrip('/')}/v1")
        evaluator_llm = llm_factory(settings.OLLAMA_LLM_MODEL, provider="openai", client=client, mode=__import__("instructor").Mode.MD_JSON)
    else:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        evaluator_llm = llm_factory(settings.OPENAI_LLM_MODEL, client=client)

    class ProjectEmbeddings(BaseRagasEmbedding):
        def embed_text(self, text: str, **kwargs):
            return get_embeddings().embed_query(text)

        async def aembed_text(self, text: str, **kwargs):
            return await asyncio.to_thread(self.embed_text, text, **kwargs)

    evaluator_embeddings = ProjectEmbeddings()
    faithfulness = Faithfulness(llm=evaluator_llm)
    context_precision = ContextPrecision(llm=evaluator_llm)
    answer_relevancy = AnswerRelevancy(llm=evaluator_llm, embeddings=evaluator_embeddings)

    results = []
    for case in CASES:
        print(f"Evaluating: {case['query']}", flush=True)
        docs = hybrid_search(case["query"], k=4)
        print(f"Retrieved {len(docs)} contexts; generating answer", flush=True)
        contexts = [mask_text(doc.page_content) for doc in docs]
        prompt = (
            "Answer the incident question using only the supplied ticket evidence. "
            "If the evidence is incomplete, state that.\n\n"
            f"Question: {case['query']}\n\nEvidence:\n" + "\n\n".join(contexts)
        )
        response = llm.invoke(prompt).content
        if not isinstance(response, str):
            response = str(response)
        print("Scoring faithfulness", flush=True)
        faithfulness_score = float(faithfulness.score(user_input=case["query"], response=response, retrieved_contexts=contexts).value)
        print("Scoring context precision", flush=True)
        context_precision_score = float(context_precision.score(user_input=case["query"], retrieved_contexts=contexts, reference=case["reference"]).value)
        print("Scoring answer relevancy", flush=True)
        answer_relevancy_score = float(answer_relevancy.score(user_input=case["query"], response=response).value)
        scores = {
            "faithfulness": faithfulness_score,
            "context_precision": context_precision_score,
            "answer_relevancy": answer_relevancy_score,
        }
        ticket_ids = [str(doc.metadata.get("ticket_number", "")) for doc in docs]
        results.append({"query": case["query"], "expected_ticket": case["relevant_ticket"], "retrieved_tickets": ticket_ids, "response": response, "scores": scores})

    metrics = {key: mean(row["scores"][key] for row in results) for key in ("faithfulness", "context_precision", "answer_relevancy")}
    report = {"evaluator_model": settings_model_name(), "case_count": len(results), "metrics": metrics, "cases": results}
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    update_readme(metrics, len(results), report["evaluator_model"])
    print(json.dumps(report, indent=2))


def settings_model_name() -> str:
    from app.config import settings
    return settings.OLLAMA_LLM_MODEL if settings.LLM_PROVIDER == "ollama" else settings.OPENAI_LLM_MODEL


def update_readme(metrics: dict[str, float], case_count: int, model_name: str) -> None:
    if not README.exists():
        return
    content = README.read_text(encoding="utf-8")
    table = (
        "| Faithfulness | Context precision | Answer relevancy | Cases | Evaluator model |\n"
        "|---:|---:|---:|---:|---|\n"
        f"| {metrics['faithfulness']:.3f} | {metrics['context_precision']:.3f} | {metrics['answer_relevancy']:.3f} | {case_count} | `{model_name}` |"
    )
    if START in content and END in content:
        before, rest = content.split(START, 1)
        _, after = rest.split(END, 1)
        content = before + START + "\n" + table + "\n" + END + after
        README.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()

import re
from functools import lru_cache
from collections import defaultdict

from rank_bm25 import BM25Okapi
from langchain_chroma import Chroma
from langchain_core.documents import Document
from app.config import settings, get_embeddings


def _store() -> Chroma:
    return Chroma(collection_name=settings.CHROMA_COLLECTION_NAME, embedding_function=get_embeddings(), persist_directory=settings.CHROMA_PERSIST_DIR)


def get_retriever(k: int = 4):
    return _store().as_retriever(search_kwargs={"k": k})


def _tokens(text: str) -> list[str]:
    # Keep error signatures like ORA-12154 and HTTP 502 available to BM25.
    return re.findall(r"[a-z0-9]+(?:[._:/-][a-z0-9]+)*", text.lower())


@lru_cache(maxsize=2)
def _cross_encoder(model_name: str):
    from sentence_transformers import CrossEncoder
    return CrossEncoder(model_name, max_length=512)


def hybrid_search(query: str, k: int = 4):
    """Dense Chroma + corpus-wide BM25, reciprocal-rank fusion, then local cross-encoder reranking."""
    store = _store()
    candidates_n = max(settings.RERANK_CANDIDATES, k)
    dense = store.similarity_search(query, k=candidates_n)
    all_docs = store.get(include=["documents", "metadatas"])
    corpus = [Document(page_content=text, metadata=meta or {}) for text, meta in zip(all_docs.get("documents") or [], all_docs.get("metadatas") or [])]
    if not corpus:
        return []
    bm25 = BM25Okapi([_tokens(doc.page_content) for doc in corpus])
    lexical_scores = bm25.get_scores(_tokens(query))
    lexical_indexes = sorted(range(len(corpus)), key=lambda idx: float(lexical_scores[idx]), reverse=True)[:candidates_n]
    lexical = [corpus[idx] for idx in lexical_indexes if lexical_scores[idx] > 0]
    scores = defaultdict(float)
    by_key = {}
    for rank, d in enumerate(dense, 1):
        key = (d.page_content, tuple(sorted(d.metadata.items())))
        scores[key] += 1 / (60 + rank); by_key[key] = d
    for rank, d in enumerate(lexical, 1):
        key = (d.page_content, tuple(sorted(d.metadata.items())))
        scores[key] += 1 / (60 + rank); by_key[key] = d
    fused = [by_key[key] for key, _ in sorted(scores.items(), key=lambda item: item[1], reverse=True)[:candidates_n]]
    if not settings.RERANKER_ENABLED or len(fused) <= 1:
        return fused[:k]
    cross_encoder = _cross_encoder(settings.RERANKER_MODEL)
    relevance = cross_encoder.predict([(query, doc.page_content) for doc in fused], batch_size=16, show_progress_bar=False)
    reranked = sorted(zip(fused, relevance), key=lambda item: float(item[1]), reverse=True)
    return [doc for doc, _ in reranked[:k]]


def search_knowledge_base(query: str, k: int = 4) -> str:
    try:
        docs = hybrid_search(query, k=k)
    except Exception as exc:
        return f"Knowledge base unavailable ({type(exc).__name__}); manual investigation required."
    if not docs:
        return "No matching historical incidents or SOPs found."
    results = []
    for i, doc in enumerate(docs, 1):
        source = doc.metadata.get("ticket_number") or doc.metadata.get("filename", "Unknown")
        results.append(f"--- Match #{i} ({doc.metadata.get('source_type', 'record')} | Ref: {source}) ---\n{doc.page_content}")
    return "\n\n".join(results)

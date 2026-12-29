from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_openai import ChatOpenAI, OpenAIEmbeddings


class Settings(BaseSettings):
    LLM_PROVIDER: Literal["ollama", "openai"] = "ollama"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_LLM_MODEL: str = "qwen2.5-coder:7b"
    OLLAMA_EMBED_MODEL: str = "nomic-embed-text"
    OPENAI_API_KEY: str = ""
    OPENAI_LLM_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBED_MODEL: str = "text-embedding-3-small"
    CHROMA_PERSIST_DIR: str = "./chroma_db"
    CHROMA_COLLECTION_NAME: str = "incident_knowledge_base"
    OPENSEARCH_ENABLED: bool = False
    OPENSEARCH_HOST: str = "https://localhost:9200"
    OPENSEARCH_USER: str = "admin"
    OPENSEARCH_PASSWORD: str = ""
    OPENSEARCH_INDEX: str = "prod-app-logs-*"
    OPENSEARCH_CA_CERTS: str = ""
    OPENSEARCH_WINDOW_MINUTES: int = Field(default=15, ge=1, le=1440)
    SERVICENOW_INSTANCE_URL: str = ""
    SERVICENOW_USERNAME: str = ""
    SERVICENOW_PASSWORD: str = ""
    SERVICENOW_TABLE: str = "incident"
    SERVICENOW_WEBHOOK_TOKEN: str = ""
    SERVICENOW_GROUP_SYS_IDS: dict[str, str] = Field(default_factory=dict)
    SERVICENOW_RESOLVED_STATE: str = "6"
    REMEDIATION_MODE: Literal["dry_run"] = "dry_run"
    LOGS_MAX_CHARS: int = Field(default=12000, ge=1000, le=100000)
    OBSERVABILITY_PROVIDER: Literal["none", "langsmith", "phoenix"] = "none"
    LANGSMITH_API_KEY: str = ""
    LANGSMITH_PROJECT: str = "servicenow-ai-copilot"
    PHOENIX_COLLECTOR_ENDPOINT: str = "http://localhost:6006"
    PHOENIX_API_KEY: str = ""
    PHOENIX_PROJECT_NAME: str = "servicenow-ai-copilot"
    RERANKER_ENABLED: bool = True
    RERANKER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    RERANK_CANDIDATES: int = Field(default=20, ge=4, le=100)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def get_llm(temperature: float = 0.0):
    if settings.LLM_PROVIDER == "openai":
        if not settings.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY is missing")
        return ChatOpenAI(model=settings.OPENAI_LLM_MODEL, api_key=settings.OPENAI_API_KEY, temperature=temperature)
    return ChatOllama(model=settings.OLLAMA_LLM_MODEL, base_url=settings.OLLAMA_BASE_URL, temperature=temperature)


def get_embeddings():
    if settings.LLM_PROVIDER == "openai":
        if not settings.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY is missing")
        return OpenAIEmbeddings(model=settings.OPENAI_EMBED_MODEL, api_key=settings.OPENAI_API_KEY)
    return OllamaEmbeddings(model=settings.OLLAMA_EMBED_MODEL, base_url=settings.OLLAMA_BASE_URL)

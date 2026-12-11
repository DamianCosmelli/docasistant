"""Configuración centralizada (todo por variables de entorno)."""
import os
from dataclasses import dataclass, field


def _parse_budgets(raw: str) -> dict[str, int]:
    """'local=24000,api=400000' -> {'local': 24000, 'api': 400000}"""
    out: dict[str, int] = {}
    for part in raw.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = int(v.strip())
    return out


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://rag:rag@db:5432/rag")

    # Gateway LiteLLM (API compatible con OpenAI)
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://litellm:4000")
    llm_api_key: str = os.getenv("LLM_API_KEY", "sk-cambiar")
    default_chat_model: str = os.getenv("DEFAULT_CHAT_MODEL", "local")
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "600"))

    # Embeddings (siempre locales, servidos vía LiteLLM -> Ollama)
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "embeddings")
    embedding_dim: int = int(os.getenv("EMBEDDING_DIM", "1024"))
    tokenizer_model: str = os.getenv("TOKENIZER_MODEL", "BAAI/bge-m3")
    chunk_max_tokens: int = int(os.getenv("CHUNK_MAX_TOKENS", "512"))

    # Archivos
    data_dir: str = os.getenv("DATA_DIR", "/data")
    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "10"))

    # Retrieval
    top_k: int = int(os.getenv("TOP_K", "8"))
    candidates: int = int(os.getenv("RETRIEVAL_CANDIDATES", "40"))

    # Presupuesto de contexto (en caracteres) por modelo. Decide si un resumen
    # se hace de una pasada o con map-reduce.
    context_budgets: dict[str, int] = field(
        default_factory=lambda: _parse_budgets(
            os.getenv("MODEL_CONTEXT_CHARS", "local=24000,api=400000")
        )
    )
    max_summary_docs: int = int(os.getenv("MAX_SUMMARY_DOCS", "5"))
    map_workers: int = int(os.getenv("MAP_WORKERS", "2"))

    # Informes
    report_template: str = os.getenv("REPORT_TEMPLATE", "")  # .docx de referencia opcional


settings = Settings()

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".md", ".txt"}


def context_budget(model: str) -> int:
    return settings.context_budgets.get(model, min(settings.context_budgets.values(), default=24000))

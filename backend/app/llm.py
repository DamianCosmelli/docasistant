"""Cliente único hacia el gateway LiteLLM.

El resto del código nunca sabe si el modelo es local (Ollama/vLLM) o por API
(Claude/OpenAI): solo usa los alias definidos en litellm/config.yaml.
"""
from openai import OpenAI

from .config import settings

_client = OpenAI(
    base_url=settings.llm_base_url,
    api_key=settings.llm_api_key,
    timeout=settings.llm_timeout_s,
    max_retries=2,
)


def chat(messages: list[dict], model: str | None = None, temperature: float = 0.2) -> str:
    resp = _client.chat.completions.create(
        model=model or settings.default_chat_model,
        messages=messages,
        temperature=temperature,
    )
    return (resp.choices[0].message.content or "").strip()


def embed(texts: list[str], batch_size: int = 32) -> list[list[float]]:
    vectors: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        resp = _client.embeddings.create(model=settings.embedding_model, input=texts[i : i + batch_size])
        vectors.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
    return vectors


def list_models() -> list[str]:
    return sorted(m.id for m in _client.models.list().data if m.id != settings.embedding_model)

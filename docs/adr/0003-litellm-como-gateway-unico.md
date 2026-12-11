# 0003 — LiteLLM como gateway único de modelos

## Estado

Aceptada.

## Contexto

El proyecto necesita poder correr 100% on-premise (Ollama, y a futuro vLLM
en producción con GPU) pero también poder usar un proveedor por API (Claude,
OpenAI) sin reescribir el backend. Cada proveedor tiene su propio SDK,
formato de autenticación y, en el caso de Ollama vs. OpenAI-compatible vs.
Anthropic, convenciones de API distintas.

Si el backend llamara directo a cada proveedor, cambiar de `local` a `api`,
o de Ollama a vLLM, implicaría tocar `backend/app/llm.py` y probablemente
ramificar la lógica de chat según el proveedor activo.

## Decisión

Todas las llamadas a modelos pasan por un gateway LiteLLM
(`ghcr.io/berriai/litellm`) que expone una única API compatible con OpenAI.
El backend solo conoce tres alias definidos en `litellm/config.yaml`:

- `local` → `ollama_chat/qwen2.5:7b-instruct` (en producción, bloque
  `hosted_vllm/...` comentado, listo para descomentar).
- `api` → `anthropic/claude-sonnet-5-5` (o el bloque OpenAI comentado).
- `embeddings` → `ollama/bge-m3`, siempre local (ver
  [ADR-0001](0001-embeddings-siempre-locales.md)).

`backend/app/llm.py` usa el cliente `openai.OpenAI` apuntando a
`http://litellm:4000` con esos alias como `model`; nunca sabe qué proveedor
real responde.

## Consecuencias

- Pasar a vLLM en producción, agregar un proveedor o cambiar el modelo local
  es editar `litellm/config.yaml`; el backend no cambia.
- LiteLLM centraliza reintentos (`router_settings.num_retries`) y timeouts
  (`request_timeout`) para todos los proveedores por igual.
- Se suma un servicio más al stack (uno de los pocos que sí se justifica,
  a diferencia de Redis en [ADR-0002](0002-postgres-como-cola-sin-redis.md)),
  con su propio healthcheck y latencia de un hop adicional.
- La seguridad de las API keys de proveedores externos (`ANTHROPIC_API_KEY`,
  etc.) queda concentrada en un solo servicio con `LITELLM_MASTER_KEY` como
  única clave que el resto del sistema necesita conocer.

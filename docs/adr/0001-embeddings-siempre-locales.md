# 0001 — Embeddings siempre locales

## Estado

Aceptada.

## Contexto

El backend puede resolver el chat (`local` u `api`) con un modelo on-premise
(Ollama/vLLM) o con un proveedor externo (Claude, OpenAI) a través de
LiteLLM. Pero antes de poder chatear hay que indexar: cada chunk de cada
documento subido se convierte en un vector de embedding que queda guardado
en Postgres (`pgvector`).

Si el modelo de embeddings también pudiera ser `api`, dos problemas:

- El contenido completo de cada documento subido saldría hacia un proveedor
  externo en el momento de indexar, exista o no la intención de usar ese
  proveedor para responder preguntas.
- Cambiar el modelo de chat de `local` a `api` (o viceversa) obligaría a
  reindexar toda la biblioteca si el embedding estuviera atado a esa misma
  elección.

## Decisión

El alias `embeddings` en `litellm/config.yaml` apunta siempre a un modelo
servido localmente (`bge-m3` vía Ollama), sin alternativa por API. Es
independiente del alias `local`/`api` que resuelve el chat.

## Consecuencias

- El contenido de los documentos nunca sale del entorno on-premise al
  indexar, independientemente de qué modelo de chat se use para responder.
- Elegir `local` o `api` para una pregunta no afecta el índice: no hace
  falta reindexar al cambiar de modelo de chat.
- Si se cambia el modelo de embeddings (`EMBEDDING_MODEL`), sí hay que
  ajustar `EMBEDDING_DIM`, recrear la tabla `chunks` y reprocesar toda la
  biblioteca, porque los vectores de distintos modelos no son comparables
  entre sí (ver `README.md`, sección Configuración).

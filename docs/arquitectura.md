# Arquitectura

## Visión general

Document AI Assistant es un RAG de documentos de un solo tenant, pensado para correr completo on-premise
(incluido el LLM) y poder usar un proveedor externo como alternativa sin tocar
el backend. La ingesta es asíncrona: subir un documento solo lo encola, un
worker separado lo procesa.

```
                 ┌──────────── ingesta (asíncrona) ────────────┐
 UI Chainlit ──► API FastAPI ──► Postgres (cola + pgvector) ◄── Worker (Docling + OCR Tesseract)
   :8501           :8000              ▲                              │
                     │                │ búsqueda híbrida             │ embeddings
                     ▼                │ (vectores + full-text ES)    ▼
               LiteLLM gateway :4000 ─┴──► local: Ollama (qwen2.5 + bge-m3)
                                          api:   Claude / OpenAI
                     │
                     ▼
                  Pandoc ──► informe descargable
```

## Componentes

| Servicio | Rol | Código |
|---|---|---|
| `ui` | Chat (Chainlit): carga de archivos, selector de modelo/modo/alcance, descarga de informes | [ui/app.py](../ui/app.py) |
| `api` | FastAPI: endpoints de documentos, chat e informes | [backend/app/main.py](../backend/app/main.py) |
| `worker` | Toma documentos `pending` de la base, convierte con Docling, chunkea e indexa | [backend/app/worker.py](../backend/app/worker.py) |
| `db` | Postgres 16 + pgvector: metadatos, chunks, embeddings, cola de ingesta | [backend/app/schema.sql](../backend/app/schema.sql) |
| `litellm` | Gateway único hacia los modelos (`local`, `api`, `embeddings`) | [litellm/config.yaml](../litellm/config.yaml) |
| `ollama` | LLM y embeddings on-premise | `docker-compose.yml` |

`api` y `worker` comparten la misma imagen (`backend/Dockerfile`) y el mismo
código; solo cambia el comando (`uvicorn` vs `python -m app.worker`). Esto
mantiene un único árbol de dependencias y permite escalar el worker de forma
independiente (`docker compose up -d --scale worker=2`).

## Flujos

### Ingesta de un documento

1. `POST /documents` calcula el SHA-256, guarda el archivo en `/data` y crea
   una fila en `documents` con `status='pending'` (202 inmediato).
2. El worker reclama el documento más antiguo pendiente con
   `SELECT ... FOR UPDATE SKIP LOCKED` (ver [ADR-0002](adr/0002-postgres-como-cola-sin-redis.md)),
   lo marca `processing`.
3. Docling convierte el archivo a su modelo de documento (con OCR Tesseract
   para páginas escaneadas) y lo trocea con `HybridChunker` respetando
   encabezados y tokens del tokenizador de embeddings.
4. Cada chunk se embebe (siempre local, vía LiteLLM → Ollama/bge-m3) y se
   inserta junto con su vector y su texto; el documento pasa a `ready`.
5. Si algo falla, el documento queda en `error` con el motivo; si el worker
   muere a mitad de proceso, el documento se reencola pasados 30 minutos.

### Consulta (modo `qa`)

1. La pregunta se embebe y se corre una búsqueda híbrida en una sola consulta
   SQL: ranking por similitud de vector (`pgvector`, HNSW) y ranking por
   `ts_rank_cd` sobre `tsvector` en español, fusionados con Reciprocal Rank
   Fusion (ver [backend/app/retrieval.py](../backend/app/retrieval.py)).
2. Los `top_k` fragmentos se arman como bloques numerados `[n]` y se pasan al
   LLM con instrucciones estrictas de citar solo lo provisto.
3. La respuesta incluye las fuentes (documento, página, encabezado) para que
   la UI las muestre junto a cada cita.

### Resumen (modo `summary`)

1. Se resuelve el alcance: documentos puntuales o, si la biblioteca es chica
   (`MAX_SUMMARY_DOCS`), toda la biblioteca.
2. Se arma el texto completo de esos documentos a partir de sus chunks en
   orden. Si entra en el presupuesto de contexto del modelo
   (`MODEL_CONTEXT_CHARS`), se resume en una sola pasada.
3. Si no entra, se divide en lotes, se resume cada lote en paralelo
   (map) y se reducen los resultados por niveles hasta que entran en una
   sola pasada final (reduce).
4. El modo se detecta automáticamente por palabras clave en la pregunta
   (`resumen`, `síntesis`, etc.) salvo que la UI lo fuerce.

### Informes

1. `POST /reports` reusa `summarize_text` del modo resumen (o, si la
   biblioteca es grande y no hay documentos elegidos, los fragmentos más
   relevantes de una búsqueda híbrida) pidiéndole al LLM un Markdown con
   título, secciones y una lista de fuentes.
2. Pandoc convierte ese Markdown al formato pedido (`docx`, `odt`, `html`,
   o se guarda tal cual si es `md`), con plantilla `.docx` corporativa
   opcional.
3. El informe queda registrado en `reports` y disponible para descarga.

## Modelos y gateway

El backend nunca habla directo con Ollama, Claude u OpenAI: siempre pasa por
LiteLLM, que expone tres alias estables (`local`, `api`, `embeddings`). Pasar
de Ollama a vLLM en producción, o agregar un proveedor de API, es un cambio
en `litellm/config.yaml` que no toca el backend (ver
[ADR-0003](adr/0003-litellm-como-gateway-unico.md)).

## Decisiones registradas (ADRs)

Ver [docs/adr](adr/) para el detalle y las alternativas descartadas de cada
decisión:

- [0001 — Embeddings siempre locales](adr/0001-embeddings-siempre-locales.md)
- [0002 — Postgres como cola, sin Redis](adr/0002-postgres-como-cola-sin-redis.md)
- [0003 — LiteLLM como gateway único de modelos](adr/0003-litellm-como-gateway-unico.md)
- [0004 — Búsqueda híbrida con RRF](adr/0004-busqueda-hibrida-con-rrf.md)
- [0005 — Dos modos de chat con detección automática](adr/0005-dos-modos-de-chat.md)
- [0006 — Pandoc para generar informes](adr/0006-pandoc-para-informes.md)
- [0007 — Deduplicación por SHA-256](adr/0007-deduplicacion-por-sha256.md)

## Fuera del alcance del MVP

Ver la sección "Fuera del MVP" en el [README](../README.md): workspaces y
permisos (Postgres RLS), reranker en dos etapas, informes en PDF,
observabilidad (Langfuse), evaluación (Ragas) y autenticación.

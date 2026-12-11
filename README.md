# Document AI Assistant

Aplicación para cargar documentos (txt, md, docx, doc, PDF con texto o escaneado), consultarlos en un chat con citas, pedir resúmenes y descargar informes generados (DOCX, MD, ODT, HTML).

## Arquitectura

Detalle de componentes, flujos y decisiones de diseño en
[docs/arquitectura.md](docs/arquitectura.md) y [docs/adr/](docs/adr/).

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

| Servicio | Rol |
|---|---|
| `ui` | Chat (Chainlit): carga de archivos, selector de modelo/modo/alcance, descarga de informes |
| `api` | FastAPI: documentos, chat, informes |
| `worker` | Toma documentos pendientes de la base (`FOR UPDATE SKIP LOCKED`), convierte con Docling, hace chunking e indexa |
| `db` | Postgres 16 + pgvector: metadatos, chunks, embeddings, cola de ingesta |
| `litellm` | Gateway único hacia los modelos (`local`, `api`, `embeddings`) |
| `ollama` | LLM y embeddings on-premise |

Decisiones del MVP:
- **Embeddings siempre locales** (bge-m3, 1024 dim): el contenido no sale al indexar y cambiar de LLM no obliga a reindexar.
- **Sin Redis**: la propia base funciona como cola. Escala con `--scale worker=N`.
- **Dos modos de chat**: *consulta* (top-k híbrido con citas `[n]`) y *resumen* (documento completo; si no entra en el contexto del modelo, map-reduce). El modo automático detecta palabras como "resumen" o "síntesis".
- **Informes**: el LLM escribe Markdown y Pandoc lo convierte (con plantilla Word opcional).
- **Deduplicación** por SHA-256 al subir.

## Puesta en marcha

Requisitos: Docker + Docker Compose, unos 16 GB de RAM (CPU) y 15 GB de disco. GPU NVIDIA opcional (ver `docker-compose.yml`).

```bash
cp .env.example .env          # definir LITELLM_MASTER_KEY y, si se usa, ANTHROPIC_API_KEY
docker compose up -d --build
docker compose logs -f ollama # la primera vez descarga qwen2.5:7b-instruct y bge-m3
```

- UI: http://localhost:8501
- API (Swagger): http://localhost:8000/docs

El primer documento tarda más: el worker descarga el tokenizador de bge-m3 y, si hay PDFs, los modelos de layout de Docling (quedan cacheados en el volumen `models`).

## Uso

En la UI:
- Adjuntá archivos con el clip (hasta 10 MB). El estado se actualiza solo hasta que el documento queda listo.
- Engranaje: **modelo** (`local` / `api`), **modo** (automático, consulta, resumen) y **alcance** (un documento o toda la biblioteca).
- `/docs` lista la biblioteca · `/informe <pedido>` genera un documento descargable · `/ayuda`.

Por API:

```bash
curl -F "file=@contrato.pdf" localhost:8000/documents
curl localhost:8000/documents
curl -X POST localhost:8000/chat -H 'content-type: application/json' \
     -d '{"question":"¿Cuál es el monto del contrato?","model":"local"}'
curl -X POST localhost:8000/reports -H 'content-type: application/json' \
     -d '{"instruction":"informe ejecutivo de riesgos","doc_ids":["<uuid>"],"format":"docx"}'
curl -OJ localhost:8000/reports/<report_id>/download
```

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/documents` | Subir archivo (202, queda `pending`) |
| GET | `/documents`, `/documents/{id}` | Estado: `pending` → `processing` → `ready` / `error` |
| GET | `/documents/{id}/markdown` | Texto extraído por Docling |
| POST | `/documents/{id}/reprocess` | Volver a indexar |
| DELETE | `/documents/{id}` | Borra documento, chunks y archivo |
| POST | `/chat` | `question`, `doc_ids?`, `model?`, `mode` (`auto`/`qa`/`summary`), `history?` |
| POST | `/reports` | `instruction`, `doc_ids?`, `model?`, `format` (`docx`/`md`/`odt`/`html`) |
| GET | `/reports`, `/reports/{id}/download` | Historial y descarga |
| GET | `/models` | Alias disponibles en el gateway |

## Configuración

Todo por `.env` (ver `.env.example`). Las variables más relevantes:

- `MODEL_CONTEXT_CHARS=local=24000,api=400000`: presupuesto de contexto por modelo. Define cuándo un resumen pasa a map-reduce. Ajustalo al modelo local que uses.
- `MAX_SUMMARY_DOCS`: cantidad máxima de documentos en un resumen completo. Si se supera, el informe se arma con los fragmentos más relevantes.
- `REPORT_TEMPLATE`: ruta a un `.docx` de referencia para aplicar estilos corporativos a los informes.
- Para cambiar de modelos se edita `litellm/config.yaml`. Si cambiás el modelo de embeddings, ajustá `EMBEDDING_DIM`, recreá la tabla `chunks` y reprocesá los documentos.

### Pasar a vLLM en producción

Levantá vLLM (con GPU) y reemplazá el modelo `local` en `litellm/config.yaml` por el bloque `hosted_vllm/...` que está comentado. El backend no cambia.

## Estructura

```
document-ai-assistant/
├── docker-compose.yml
├── .env.example
├── litellm/config.yaml
├── backend/
│   ├── Dockerfile, requirements.txt
│   └── app/
│       ├── main.py        # endpoints
│       ├── worker.py      # cola de ingesta
│       ├── ingest.py      # Docling + HybridChunker + embeddings
│       ├── retrieval.py   # búsqueda híbrida con RRF
│       ├── chat.py        # consulta con citas y resumen map-reduce
│       ├── reports.py     # informes con Pandoc
│       ├── llm.py, db.py, config.py, schema.sql
└── ui/
    ├── Dockerfile, requirements.txt
    ├── .chainlit/config.toml  # nombre y descripción de la app
    └── app.py             # Chainlit
```

## Fuera del MVP (próximas fases)

- Workspaces, colecciones, usuarios y permisos (Postgres RLS), con política de sensibilidad por colección (solo `local`).
- Reranker (bge-reranker-v2-m3) y ficha por documento para búsqueda en dos etapas.
- Informes en PDF (Typst), plantillas por tipo de informe.
- Observabilidad (Langfuse) y evaluación (Ragas).
- Autenticación en la UI y en la API.

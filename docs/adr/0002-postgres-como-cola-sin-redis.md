# 0002 — Postgres como cola de ingesta, sin Redis

## Estado

Aceptada.

## Contexto

Subir un documento dispara un procesamiento costoso (conversión con Docling,
OCR si hace falta, chunking, embeddings) que no debe bloquear la respuesta
de `POST /documents`. Hace falta algún mecanismo de cola entre la API (que
encola) y uno o más workers (que procesan).

La opción habitual es sumar Redis (o una cola dedicada tipo RabbitMQ/Celery).
Para un MVP de un solo tenant, eso significa un servicio más para levantar,
monitorear y mantener disponible, sin necesidad de sus garantías (pub/sub,
prioridades, TTLs) ya que acá alcanza con "tomar el próximo pendiente sin
que dos workers tomen el mismo".

## Decisión

La tabla `documents` funciona como cola: cada fila tiene un `status`
(`pending` → `processing` → `ready`/`error`). El worker reclama trabajo con:

```sql
UPDATE documents SET status = 'processing', ...
WHERE id = (
    SELECT id FROM documents WHERE status = 'pending'
    ORDER BY created_at
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, ...
```

`FOR UPDATE SKIP LOCKED` permite correr varios workers en paralelo
(`docker compose up -d --scale worker=2`) sin que se pisen: el que llega
después simplemente salta la fila bloqueada por el otro.

Si un worker muere a mitad de un documento, una consulta de reencolado
(`REQUEUE_SQL`, ver [worker.py](../../backend/app/worker.py)) vuelve a poner
en `pending` todo lo que quedó `processing` hace más de 30 minutos.

## Consecuencias

- Un servicio menos en `docker-compose.yml`: no hay que levantar, exponer ni
  respaldar Redis.
- El estado de la cola es consistente con el resto de los metadatos del
  documento porque vive en la misma transacción/base.
- Escalar el throughput de ingesta es `--scale worker=N`, sin tocar código.
- Postgres no es una cola de propósito general: no hay prioridades,
  reintentos con backoff configurable ni métricas de cola listas para usar.
  Si el volumen de ingesta creciera mucho o se necesitaran esas garantías,
  esta decisión debería revisarse.
- El polling del worker (`time.sleep(2)` entre intentos cuando no hay
  trabajo) agrega hasta ~2s de latencia antes de empezar a procesar un
  documento recién subido; aceptable para este MVP.
